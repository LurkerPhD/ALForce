"""
Fortran 77/90 recursive-descent parser.

Takes a token stream from the lexer and produces an AST
using the node types defined in ast_nodes.py.
"""

from copy import deepcopy
from dataclasses import dataclass, replace
from typing import (Any, Callable, Dict, Iterator, List, Optional, Tuple, cast,
                    TypeVar, Union, TYPE_CHECKING, Literal as TypingLiteral)

if TYPE_CHECKING:
    from src.diagnostics import DiagnosticCollector, SourceLocation

from src.lexer.lexer import (Token, TokenKind, FORTRAN_KEYWORDS,
                             ends_statement as _ends_statement)
from src.ast_nodes import (
    Program, Subroutine, Function, BlockData, Module, Submodule,
    Declaration, VariableInfo, Assignment, PointerAssignment, Call, IfBlock,
    BlockConstruct, AssociateConstruct, Association, DoLoop, Goto, ComputedGoto, ArithmeticIf, Return,
    Stop, IoStatement, Format, DataStmt, SelectCase, SelectType,
    WhereConstruct, ForallConstruct,
    BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, FunctionCall,
    ArrayConstructor,
    SubstringRef, ImpliedDo, Allocate, Deallocate, NullifyStmt, UseStmt,
    MemberAccess, TypeDeclaration, TypeMember,
    StructureDeclaration, InterfaceBlock,
    FortranType,
    ASTNode, NodeType
)


from src.parser._expr_mixin import (
    _ExprMixin, NativeExpressionSlot, NativeTypeSelectorSlot,
)
from src.parser.production_cursor import (
    AstOnlyTokenInput, BranchCursor, CanonicalTokenChoice, ProductionCursor, ReadToken,
)
from src.diagnostics import Diagnostic, DiagnosticCollector
from src.io_specifiers import CHAR_EXPR_IO_SPECS as _CHAR_EXPR_IO_SPECS
from src.kind_defaults import (
    KIND_CHARACTER,
    kind_of_literal as _kind_of_literal,
)

IfBranchPhase = TypingLiteral["THEN", "ELSEIF", "ELSE"]


# Bound to ASTNode at the parser class below: a parse method's node type.
_T = TypeVar("_T", bound="ASTNode")

# The node types that carry a program-unit's `is_elemental` / `is_pure`
# prefix flags (SUBROUTINE and FUNCTION only — Program/Module/BlockData do
# not declare them).
_PrefixFlags = Union[Subroutine, Function]

# The node types that can host a CONTAINS section (and therefore carry a
# `contains` list): a PROGRAM, a MODULE — and a SUBMODULE, which hosts the
# ``MODULE PROCEDURE`` bodies of the procedures its ancestor declared
# (F2018 15.6.2.5).
_HasContains = Union[Program, Module, Submodule, Subroutine, Function]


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
    declared_type_names: frozenset[str]
    output_format_names: frozenset[str]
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


# Block-END keywords: `END IF` / `END DO` / ... close a CONSTRUCT, not the
# program unit.  Every site that consumes a bare `END` must consult this,
# because the token stream is identical — `END` then a keyword — whether the
# keyword is `IF` or `SUBROUTINE`.
_BLOCK_END_KEYWORDS = frozenset({
    "IF", "DO", "SELECT", "WHERE", "FORALL", "BLOCK", "ASSOCIATE",
    "CRITICAL", "INTERFACE", "TYPE", "ENUM", "TEAM", "PROCEDURE",
})

# The SECOND words an END statement is allowed to carry (F2018 3.67 — "END
# statement" — with the R-grammar of every ``end-*-stmt``).
#
# This is a CLOSED list because Fortran has no reserved words (F2018 5.5.2:
# "A statement keyword is not a reserved word"): a name with any other
# spelling after END is NOT an END statement, and treating it as one
# terminates the program unit in the middle of its body.  ``END FILE (10)``
# is the sharpest case — FILE is in this list and the statement is an I/O
# data transfer statement (F2018 12.5.6.4, R1213), so it must leave the unit
# open.  A bare "the next token is a KEYWORD" test instead ended the unit
# there, and everything after the statement leaked out as a synthetic
# ``implied_program`` (measured: ``n = 7`` and its PRINT never ran).
#
# ``CHANGE`` is here for ``END CHANGE TEAM``; the TEAM statement's own third
# word is consumed by the caller that recognises the construct.
_END_STMT_WORDS = frozenset({
    # Program units (F2018 5.1 R502/R504/R1404/R1416/R1420/R1421).
    "PROGRAM", "SUBROUTINE", "FUNCTION", "PROCEDURE", "MODULE",
    "SUBMODULE", "BLOCK",
    # Constructs closed by an END statement (R1103 and the construct Rs).
    "IF", "DO", "SELECT", "WHERE", "FORALL", "ASSOCIATE", "CRITICAL",
    "TEAM", "CHANGE", "TYPE", "ENUM", "INTERFACE",
    # Data transfer — ``END FILE`` writes an endfile record (12.5.6.4).
    "FILE",
})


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


class ParseError(Exception):
    def __init__(self, msg: str, token: Optional[Token] = None) -> None:
        if token:
            msg = f"{msg} at line {token.line}, col {token.col}: '{token.value}'"
        super().__init__(msg)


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
            from src.diagnostics import DiagnosticCollector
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
        # Names this file's TYPE definitions introduce, lowercased.  A
        # ``TYPE name`` statement is an OUTPUT statement or a declaration
        # depending on whether ``name`` denotes a derived type (see
        # ``_at_type_output_stmt``), and the definition itself is the only
        # place to learn that — a ``TYPE`` output statement cannot introduce
        # a type.  One set, written where the block is parsed.
        self._declared_type_names: set = set()
        # Format names this file has used in a ``TYPE`` OUTPUT statement.
        # ``TYPE fmt`` with an empty output list is spelled exactly like a
        # definition header (``type point``), and the only evidence is the
        # name's own role — recorded here the first time the statement is
        # recognized, so its later occurrences stay output statements too.
        self._output_format_names: set = set()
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
        slots = getattr(self, "_native_expression_slots", None)
        results = getattr(self, "_native_expression_results", None)
        list_slots = getattr(self, "_native_expression_list_slots", None)
        if list_slots is not None:
            list_slots[:] = [slot for slot in list_slots if not (
                slot.start_cursor.current.input is token_input
                and slot.start_cursor.current.position >= position)]
        if slots is None or results is None:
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
        if slots is None:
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
            frozenset(self._declared_type_names),
            frozenset(self._output_format_names),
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
        self._declared_type_names = set(checkpoint.declared_type_names)
        self._output_format_names = set(checkpoint.output_format_names)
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

    def _record_param_value(self, name: str, value: int) -> None:
        """Record a named constant DECLARED by the unit being parsed.

        The single write point for ``_param_values``, so "this name is the
        current unit's OWN constant" is recorded beside the value: a name this
        unit declares stops being a host-associated name (see
        ``_param_value``) — its own declaration is what it now denotes.
        """
        low = name.lower()
        self._param_values[low] = value
        self._host_param_names.discard(low)

    def _push_open_construct(self, name: str) -> None:
        self._open_construct_stack.append(name)

    def _pop_open_construct(self, name: str) -> None:
        if self._open_construct_stack and self._open_construct_stack[-1] == name:
            self._open_construct_stack.pop()

    def _push_if_branch(self, branch: IfBranchPhase) -> None:
        self._if_branch_stack.append(branch)

    def _set_if_branch(self, branch: IfBranchPhase) -> None:
        if not self._if_branch_stack:
            raise ParseError("IF branch state is missing", self.peek())
        self._if_branch_stack[-1] = branch

    def _pop_if_branch(self) -> None:
        if self._if_branch_stack:
            self._if_branch_stack.pop()

    def _param_value(self, name: str) -> Optional[int]:
        """The PARAMETER value *name* may be folded to at PARSE time, or None.

        ``_param_values`` is ONE flat table for the whole top-level unit, so a
        CONTAINS child's table also holds the HOST's named constants.  A host
        constant is reachable in the child by host association — but a name
        the child itself USE-associates denotes the used module's entity and
        SHADOWS the host one (F2018 19.5.4; ``use m2`` after a host
        ``integer, parameter :: i1 = 4`` makes ``i1`` the module's 8).  The
        used module's constants are not visible at parse time, so a host name
        folded here is a GUESS that the later resolution passes cannot undo —
        the fold erases the marker.

        Answering None for such a name keeps the symbol in the declaration as
        a length / kind MARKER, which is the representation the resolution
        passes (``CharLenResolutionPass`` / ``KindResolutionPass``) read with
        the scoped symbol table — where the USE-imported constant has already
        been installed and host association is the fallback rather than the
        authority.  The value is therefore never lost, only resolved one
        layer later, where the question can be answered correctly.

        Measured: gap_dg_function_kinds_4's ``integer(i1) function two()``
        folded the host's ``i1 = 4`` and answered KIND 4 where the unit's
        ``use m2`` makes it 8; gap_dg_function_charlen_2's
        ``character(len = l) function f()`` folded the host's ``l = 5``
        where its ``use m`` declares 2.
        """
        low = name.lower()
        if low in self._host_param_names:
            return None
        return self._param_values.get(low)

    def _eval_param_expr(self, expr: ASTNode) -> Optional[int]:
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
            return self._param_value(expr.name)
        if isinstance(expr, UnaryOp):
            operand = self._eval_param_expr(expr.operand)
            if operand is not None and expr.op == "-":
                return -operand
            return None
        if isinstance(expr, BinaryOp):
            return self._eval_param_binary(expr)
        if isinstance(expr, FunctionCall):
            return self._eval_param_call(expr)
        return None

    def _eval_param_binary(self, expr: BinaryOp) -> Optional[int]:
        """Evaluate a PARAMETER BinaryOp to an integer.

        Only ever called from the ``isinstance(expr, BinaryOp)`` branch
        above, so the concrete node type is the accurate annotation
        (``left``/``right``/``op`` live on BinaryOp, not on ASTNode).
        """
        left = self._eval_param_expr(expr.left)
        right = self._eval_param_expr(expr.right)
        if left is None or right is None:
            return None
        if expr.op == "+":
            return left + right
        if expr.op == "-":
            return left - right
        if expr.op == "*":
            return left * right
        if expr.op == "/":
            # Fortran integer division truncates toward zero (Python //).
            if right != 0:
                return left // right
        return None

    def _eval_param_call(self, expr: FunctionCall) -> Optional[int]:
        """Evaluate a select intrinsic call in a PARAMETER expression.

        Only ever called from the ``isinstance(expr, FunctionCall)`` branch
        above (``name``/``args`` live on FunctionCall).
        """
        name = expr.name.upper()
        args = expr.args
        if name == "KIND":
            # kind(1.0) / kind(1.0d0) / kind(1) / kind('a') -- the literal's
            # own type decides, through the shared authority (see
            # src/kind_defaults.kind_of_literal).
            #
            # NOT folded to a literal number here: a literal that carries
            # only the DEFAULT kind must stay "the default", because the
            # build flags redefine what that is.  gfortran's
            # -fdefault-real-8 -fdefault-integer-8 makes kind(1.e0) 8 and
            # kind(1) 8 (measured), so folding them to the standard 4 pinned
            # ``REAL(WP) :: SAFMIN`` to f2c_r4 in the 8-byte build and the
            # value underflowed to 0 -- right answer in the 4-byte build by
            # coincidence, wrong answer in the 8-byte one.
            if args:
                a0 = args[0]
                if isinstance(a0, Literal):
                    return _kind_of_literal(a0.lit_type, a0.kind or 0)
            return None
        if name in ("SELECTED_INT_KIND", "SELECTED_REAL_KIND"):
            if args:
                P = self._selected_kind_arg(args[0])
                if P is not None:
                    from src.kind_defaults import select_kind_from_precision
                    R = (self._selected_kind_arg(args[1])
                         if name == "SELECTED_REAL_KIND" and len(args) > 1
                         else None)
                    return select_kind_from_precision(name, P, R)
            return None
        if name == "SELECTED_CHAR_KIND":
            # The argument is a character-set NAME, not an integer, so it is
            # read from the literal text by the one rule in
            # ``kind_defaults`` — the same answer the HIR evaluator and the
            # PARAMETER renderer produce for the same call.
            if args and isinstance(args[0], Literal):
                from src.kind_defaults import select_char_kind
                return select_char_kind(args[0].value)
            return None
        return None

    def _selected_kind_arg(self, a0: ASTNode) -> Optional[int]:
        """Evaluate one argument of SELECTED_INT_KIND/SELECTED_REAL_KIND.

        Returns the integer value, or None when it is not statically
        evaluable.  WHICH kind it selects is
        :func:`src.kind_defaults.select_kind_from_precision`'s rule — the same
        one the HIR's constant evaluator applies, so a kind parameter folds to
        one number whichever layer resolves it.
        """
        if isinstance(a0, Literal):
            try:
                return int(a0.value)
            except (ValueError, TypeError):
                return None
        if isinstance(a0, Identifier):
            return self._param_value(a0.name)
        return None

    def peek(self) -> Token:
        branch = self._normalized_branch_cursor()
        item = branch.peek() if branch is not None else self._production_cursor.peek()
        if isinstance(item, ReadToken):
            if isinstance(item.token, Token):
                return item.token
            from src.parser.production_cursor import CanonicalLexicalToken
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
        from src.diagnostics import SourceLocation
        return SourceLocation(
            file=self.source_file,
            line=token.line,
            col=token.col,
        )

    def _emit_parse_error(self, message: str, token: Token) -> None:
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

    def skip_to_eol(self) -> None:
        """Skip tokens until EOL or EOF."""
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            self.advance()

    def skip_to_stmt_end(self) -> None:
        """Skip tokens until the current STATEMENT ends (EOL, ';' or EOF).

        F2018 6.3.2 makes ``;`` a statement separator, so a header may be
        followed on the SAME line by the next statement
        (``type t; integer :: x; end type``).  ``skip_to_eol`` stops only at
        the newline and therefore swallows every later statement of the line
        — including the construct's own END, after which the block runs on
        into whatever follows (measured: gap_dg_generic_15's one-line
        ``TYPE odbase`` swallowed the module's INTERFACE block, so the generic
        never resolved and ``odfname_`` was emitted undefined).
        """
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF) and not (
                self.peek().kind == TokenKind.DELIMITER
                and self.peek().value == ";"):
            self.advance()

    def _require_progress(self, iter_start: int) -> None:
        """Fail loudly when a body loop would re-parse the same token forever.

        A construct-body loop's fall-through calls ``parse_statement``, which
        for a statement it does not recognize returns ``None`` *without
        consuming a token*.  A loop that merely ignores the ``None`` then
        re-enters on that same token and spins — 100% CPU, no output, no
        diagnostic.  That is how tests/e2e_single/
        gap_kind_prefixed_char_literal.f90 hung: ``v = ck_'()'`` parsed as
        ``v = ck_`` and stranded the string literal as the next "statement".

        Each loop records ``self.pos`` on entry and calls this before
        re-entering, so a repeated position — which means the loop cannot
        terminate, the body being a pure function of that position — is
        reported at that token instead of burning CPU.  A loop whose body
        ends in ``skip_to_eol`` needs no call: the token there is never an
        EOL (the loop-top ``skip_eol`` consumed those), so that call always
        advances at least one token.
        """
        if self.pos == iter_start:
            raise ParseError(
                "no progress parsing construct body — unrecognized token",
                self.peek())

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

    def _append_implied_program(self, stmt: Optional[ASTNode],
                                units: List[ASTNode]) -> None:
        """Wrap *stmt* in an implied program and parse the remaining statements.

        The implied-program idiom appears for every top-level statement that
        is not a named program unit (assignment, declaration, CALL, ...):
        the statement and everything that follows become one synthetic
        ``PROGRAM`` body.

        ``stmt`` is Optional because the callers forward the result of
        ``parse_statement()`` (a failed statement parse yields None).  No
        caller yet passes None — a None statement would append a None body
        element, so it is ignored rather than wrapped (behaviour-preserving:
        the previous contract was merely an unenforced annotation).
        """
        if stmt is None:
            return
        prog = Program(name="implied_program", source_file=self.source_file)
        prog.body.extend(self._take_file_scope_type_blocks(units))
        prog.body.append(stmt)
        self._parse_remaining_into_body(prog.body)
        units.append(prog)

    @staticmethod
    def _take_file_scope_type_blocks(units: List[ASTNode]) -> List[ASTNode]:
        """Remove (and return) the file-scope type blocks *units* ends with.

        A derived-type / DEC STRUCTURE definition is a SPECIFICATION construct
        (F2018 R501/R1401), not a program unit, so at file scope it belongs to
        the main program's specification part — the same program unit the
        top-level declarations and executable statements belong to through
        host association.  While no program unit is open the top-level loop
        has nowhere to put a block but ``units``, so it parses one as a
        sibling node (``_parse_type_keyword``); the implied program that the
        following statement opens is where it actually belongs, and only the
        node-kind test here can say so — after the statements begin, a block
        goes straight into their body (``_parse_type_block_if_decl``).

        Leaving it a sibling is what dropped it: the HIR bridge's unit-kind
        map has no entry for a ``TypeDeclaration`` (only PROGRAM / SUBROUTINE
        / FUNCTION / BLOCK DATA / MODULE are program units), so the block and
        every ``TYPE(t)`` reference to it vanished, and the generated C++ then
        named a type nothing declared — ``'a' was not declared in this scope``
        (gfortran PR67496: ``type :: a / end type / type(a) :: x / …``).

        Only the run of blocks immediately preceding the statement is taken:
        anything else between them and the statement means this is some other
        shape, which stays exactly as parsed.  Measured breadth over
        ``tests/``: 4 files open with a type block, and the 2 that go on to
        execute a statement (PR67496, array_constructor_35) are the ones whose
        program now holds their definitions; the other 2 are type-only files
        and keep the block as the unit.
        """
        blocks: List[ASTNode] = []
        while units and isinstance(units[-1], (TypeDeclaration,
                                               StructureDeclaration)):
            blocks.insert(0, units.pop())
        return blocks

    def _reset_unit_state(self) -> None:
        """Reset per-unit PARAMETER/NAMELIST/pending-decl state.

        PARAMETER values, NAMELIST group names and any residual COMMON
        declarations are unit-scoped in Fortran.  Reset at every top-level
        unit boundary so unit A's PARAMETER (N=5) cannot leak into unit
        B's CHARACTER*(N).
        """
        self._param_values = {}
        self._host_param_names = set()
        self._namelist_groups = set()
        self._open_construct_stack = []
        self._if_branch_stack = []
        if hasattr(self, '_pending_decls'):
            self._pending_decls: List[ASTNode] = []

    def _parse_top_level_label(self) -> int:
        """Parse a top-level statement label (fixed-format LABEL or free INTEGER_LIT)."""
        if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            return int(self.advance().value)
        return 0

    def _parse_prefix_unit(self, units: List[ASTNode]) -> None:
        """Handle ELEMENTAL/PURE/RECURSIVE prefixes on a top-level unit.

        Parses the prefixed function/subroutine and appends it; skips to
        end of line when the prefix is not followed by a unit header.
        """
        is_elemental, is_pure = self._skip_func_prefixes()
        if self.peek().kind != TokenKind.KEYWORD:
            return
        keyword = self.peek().value.upper()
        if keyword in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE"):
            save_pos = self.pos
            self.advance()
            if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                self.advance()
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    self.advance()
            elif self.peek().kind == TokenKind.DELIMITER \
                    and self.peek().value == "(":
                # ``REAL(KIND=8)`` / ``INTEGER(KIND=KT)`` — a kind (or
                # CHARACTER length) specifier between the type keyword and
                # FUNCTION.  Skipping only the ``*n`` form made this a
                # non-header, so the header line was dropped and the body
                # became a second implied program (H007/V005 on the
                # function's own name).
                depth = 0
                while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                    if self.match(TokenKind.DELIMITER, "("):
                        depth += 1
                    elif self.match(TokenKind.DELIMITER, ")"):
                        depth -= 1
                        self.advance()
                        if depth <= 0:
                            break
                        continue
                    self.advance()
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                self.pos = save_pos
                func = self._try_parse_unit(self._parse_typed_function)
                if func:
                    func.is_elemental = is_elemental
                    func.is_pure = func.is_pure or is_pure
                    units.append(func)
                    return
                self.skip_to_eol()
                return
            self.pos = save_pos
        elif keyword == "FUNCTION":
            func = self._try_parse_unit(self.parse_function)
            if func:
                func.is_elemental = is_elemental
                func.is_pure = func.is_pure or is_pure
                units.append(func)
                return
            self.skip_to_eol()
            return
        elif keyword == "SUBROUTINE":
            sub = self._try_parse_unit(self.parse_subroutine)
            if sub:
                sub.is_elemental = is_elemental
                sub.is_pure = sub.is_pure or is_pure
                units.append(sub)
                return
            self.skip_to_eol()
            return

    def _parse_typed_function_header(self, keyword: str,
                                     units: List[ASTNode]) -> bool:
        """Check for a type-prefixed FUNCTION header (e.g. CHARACTER*4 FUNCTION).

        Scans ahead for the FUNCTION keyword; when found, parses the typed
        function and returns True.  Otherwise restores the position and
        returns False so the caller falls through to statement dispatch.

        ``TYPE`` / ``CLASS`` join the whitelist only for the DERIVED-TYPE
        type-spec spelling ``TYPE(name)`` / ``CLASS(name)``, told apart from
        the two other top-level uses of the keyword by the ``(`` that must
        follow it (``TYPE :: t`` and the legacy ``TYPE t`` are derived-type
        DEFINITIONS, and ``TYPE(name) :: x`` is a declaration — none of them
        has FUNCTION on the line, so the scan rejects all three on its own).
        Without this the header of ``type(t) function f() result(res)`` was
        read as a DECLARATION of the type, and the whole file — every unit in
        it — collapsed into one implied program whose ``res%i`` then resolved
        against a REAL ``res`` the implicit rule invented for the mangled
        declaration (H008; gfortran.dg/func_result_5.f90).
        """
        if keyword not in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION",
                           "COMPLEX", "LOGICAL", "CHARACTER", "BYTE",
                           "TYPE", "CLASS"):
            return False
        if keyword in ("TYPE", "CLASS") and not self._spec_has_paren():
            return False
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
            return True
        self.pos = save_pos  # restore, not a function; fall through
        return False

    def _spec_has_paren(self) -> bool:
        """True when the token after the KEYWORD at the cursor is a ``(``."""
        return (self._peek_next_kind() is TokenKind.DELIMITER
                and self._peek_next_value() == "(")

    def _parse_simple_unit_keyword(self, keyword: str,
                                   units: List[ASTNode]) -> None:
        """Parse a simple program-unit header keyword (PROGRAM/SUBROUTINE/FUNCTION/MODULE)."""
        # Each branch produces a DIFFERENT concrete unit type; the variable
        # is the common base (only ``append`` and a truthiness test follow).
        unit: Optional[ASTNode]
        if keyword == "PROGRAM":
            unit = self._try_parse_unit(self.parse_program)
        elif keyword == "SUBROUTINE":
            unit = self._try_parse_unit(self.parse_subroutine)
        elif keyword == "FUNCTION":
            unit = self._try_parse_unit(self.parse_function)
        else:
            unit = self._try_parse_unit(self.parse_module)
        if unit:
            units.append(unit)

    def _parse_implied_stmt_keyword(self, units: List[ASTNode]) -> None:
        """Parse a statement keyword in implied-program context (declarations/CALL)."""
        stmt = self.parse_statement()
        self._append_implied_program(stmt, units)

    def _parse_block_keyword(self, units: List[ASTNode]) -> None:
        """Parse a BLOCK keyword: BLOCK DATA unit, BLOCK construct, or BLOCK identifier."""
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
            self._append_implied_program(stmt, units)

    def _at_type_output_stmt(self) -> bool:
        """True when the cursor is at a ``TYPE`` OUTPUT statement.

        F2018 12.6.2 spells an output statement as ``TYPE fmt [, output-item
        ...]`` — no unit, no parentheses — so it begins with the same keyword
        as a derived-type definition and a ``TYPE name`` declaration.  What
        separates it is what follows the format operand: an output-item LIST,
        which only this statement has.  A declaration's header either ends at
        its name or continues through ``::``; a definition's header ends at
        its name or at a type-parameter list (see
        ``_type_keyword_is_followed_by_definition``).  Anything else — a
        comma, a string literal, ``*``, an integer label — is an output list.

        Measured: gap_dg_dec_type_print's ``type fmtstr, 'Character variable'``
        and ``type nmlist`` were read as declarations of type ``TYPE`` with a
        variable named ``fmtstr``, which swallowed the rest of the line as
        attributes and the next line as the variable's name.
        """
        if not self.match(TokenKind.KEYWORD, "TYPE"):
            return False
        i = self.pos + 1
        toks = self.tokens
        if i >= len(toks):
            return False
        t = toks[i]
        if t.kind in (TokenKind.EOF, TokenKind.EOL):
            return False
        # ``TYPE, attr :: name`` — the header of a definition (R727).  The
        # ``::`` is MANDATORY after the attribute list, so its presence on
        # this statement is the answer; without one a leading comma belongs
        # to an output-item list.
        if t.kind == TokenKind.DELIMITER and t.value == ",":
            return not self._has_double_colon_before_stmt_end(i)
        # ``TYPE *`` / ``TYPE n`` / ``TYPE 'literal'`` — a format operand that
        # no declaration or definition header can start with.
        if t.kind == TokenKind.STRING_LIT or t.kind == TokenKind.INTEGER_LIT:
            return True
        if t.kind == TokenKind.OPERATOR and t.value == "*":
            return True
        # ``TYPE fmt, item`` — the format is a NAME and the list follows it.
        # ``TYPE name(k)`` is a definition (type-parameter list) and
        # ``TYPE name ::`` does not exist, so a comma after the name is the
        # output list's separator.
        if t.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            j = i + 1
            if j < len(toks) and toks[j].kind == TokenKind.DELIMITER \
                    and toks[j].value == "(":
                return False        # TYPE name(k) — a definition header
            if j < len(toks) and toks[j].kind == TokenKind.DELIMITER \
                    and toks[j].value == ",":
                # ``TYPE fmt, item ...`` — an output list.  Record the format
                # name: its later ``TYPE fmt`` with an EMPTY list is spelled
                # exactly like a definition header, and this is the only
                # evidence that separates them.
                self._output_format_names.add(str(t.value).lower())
                return True
            # ``TYPE name`` with nothing after it on the line.  A definition
            # header is closed by ``END TYPE`` and by nothing else (F2018
            # R727 — a derived-type definition is a block construct), so the
            # NEXT END-family keyword settles it: ``END TYPE`` means this is
            # a definition header, any other END (or EOF) means it is a
            # ``TYPE`` output statement whose output list is empty.
            return not self._type_header_closed_by_end_type(i + 1)
        return False

    def _type_header_closed_by_end_type(self, i: int) -> bool:
        """Whether the next END-family keyword at or after *i* is ``END TYPE``.

        The structural answer to "is ``TYPE name`` a definition header?" — a
        definition is a block construct and can only be closed by ``END TYPE``
        (F2018 R727/R730), so the first end-of-construct keyword after the
        header decides.  Reading the header's name and hoping for the best is
        what made ``type nmlist`` — an output statement with no items — open a
        type that swallowed the program's remaining statements.
        """
        toks = self.tokens
        n = len(toks)
        while i < n:
            t = toks[i]
            if t.kind == TokenKind.EOF:
                return False
            if t.kind == TokenKind.KEYWORD and str(t.value).upper() == "END":
                j = i + 1
                while j < n and toks[j].kind in (TokenKind.EOL,):
                    j += 1
                if j < n and toks[j].kind in (TokenKind.KEYWORD,
                                              TokenKind.IDENTIFIER):
                    return str(toks[j].value).upper() == "TYPE"
                return False
            # ``ENDTYPE`` lexes as one keyword in fixed form.
            if t.kind == TokenKind.KEYWORD and str(t.value).upper() == "ENDTYPE":
                return True
            i += 1
        return False

    def _has_double_colon_before_stmt_end(self, i: int) -> bool:
        """Whether a ``::`` appears on the statement starting at *i*.

        The separator that makes ``TYPE, attr, attr :: name`` a DEFINITION
        (F2018 R727) is mandatory there, so its presence settles the shape
        before any name is read.  The scan stops at the statement's end
        (newline or ``;``) and ignores the ``:`` inside a parenthesized
        attribute such as ``BIND(C)``.
        """
        toks = self.tokens
        n = len(toks)
        depth = 0
        while i < n:
            t = toks[i]
            if t.kind in (TokenKind.EOF, TokenKind.EOL):
                return False
            if t.kind == TokenKind.DELIMITER:
                if t.value == "(":
                    depth += 1
                elif t.value == ")":
                    depth -= 1
                elif t.value == ":" and depth == 0:
                    # ``::`` lexes as two ``:`` delimiters (see
                    # ``_skip_type_colons``), so ONE at depth 0 is enough.
                    return True
                elif t.value == ";" and depth == 0:
                    return False
            i += 1
        return False

    def _at_derived_type_def(self) -> bool:
        """True when the cursor is at a ``TYPE`` that begins a derived-type
        definition (F2018 R727 ``TYPE [ , type-attr-spec-list ] :: name``).

        Three spellings reach here and all three are one construct: the bare
        ``TYPE :: name``, the attribute-list form ``TYPE, PUBLIC :: name``
        (R728: ABSTRACT | access-spec | BIND(C) | EXTENDS(parent)), and the
        legacy ``TYPE name``.  Recognizing only the first two let the
        attribute-list form fall through to ``parse_statement``, which read
        ``TYPE`` as a *type spec* and the rest as a variable declaration —
        the whole TYPE..END TYPE block vanished and the module carried a
        variable whose base type was the literal string ``TYPE``
        (type_mapping E013; test-drive src/testdrive.F90's
        ``type, public :: color_output``).

        The token after ``TYPE`` decides it: ``(`` starts the type-declaration
        statement ``TYPE(name) :: v``, which is the only other statement that
        begins with this keyword.

        What follows the NAME decides the one case that looks identical up to
        that point.  A definition's header is complete at its name — the name
        is followed by end-of-line, or by a type-parameter list ``(k)``
        (F2018 R727/R729), and anything else must be separated from it by
        ``::``.  A ``TYPE`` OUTPUT statement (F2018 12.6.2 ``TYPE fmt, item
        ...``) instead continues with a comma into its output-item list.  Read
        as a definition, ``type fmtstr, 'x'`` swallowed the following line as
        the type's only component and the real ``TYPE`` statement vanished —
        measured: gap_dg_dec_type_print's ``type fmtstr, 'Character variable'``
        / ``type nmlist``, which produced ``struct fmtstr { ... nmlist; }`` and
        then refused at codegen because ``nmlist`` (a namelist GROUP name) is
        no type at all.
        """
        if not self.match(TokenKind.KEYWORD, "TYPE"):
            return False
        if self.pos + 1 >= len(self.tokens):
            return False
        # A ``TYPE`` OUTPUT statement first (``TYPE *``, ``TYPE n``,
        # ``TYPE 'literal'``, ``TYPE fmt, item ...``) — the one spelling that
        # is not definition-shaped at all.  Asking it here, before the
        # header-shape rules below, is what keeps ``TYPE *`` out of
        # ``parse_type_block`` (which read the ``*`` as the block's name and
        # then swallowed the ``PRINT`` lines as members).
        if self._at_type_output_stmt():
            return False
        nxt = self.tokens[self.pos + 1]
        if nxt.kind in (TokenKind.EOF, TokenKind.EOL):
            return False
        if nxt.kind == TokenKind.DELIMITER:
            if nxt.value not in (":", ","):
                return False
            if nxt.value == ",":
                # ``_at_type_output_stmt`` above already refused the output
                # reading (it requires its ``::``-less shape), and R727 makes
                # the ``::`` MANDATORY after a type-attr-spec-list — so a
                # leading comma that survived that check is a definition.
                return True
            return True
        # ``TYPE name`` / ``TYPE name(k)`` — a definition unless the name runs
        # into a comma (an output list) instead of ending the header.
        return self._type_keyword_is_followed_by_definition()

    #: Tokens that may legally follow a derived type's NAME inside its
    #: definition header: nothing (end of line / statement), or a
    #: type-parameter list (F2018 R729) — after which the header is done too.
    def _type_keyword_is_followed_by_definition(self) -> bool:
        """Whether a ``TYPE`` header that is not ``TYPE(...)`` is a definition.

        Walks the header from just after the keyword and answers from what
        ENDS it:

        * ``TYPE, <attr-list> ::`` — a definition (R727); the ``::`` is
          mandatory after the list, so its presence is the answer.
        * ``TYPE <name>`` followed by end of line / EOF — a definition.
        * ``TYPE <name> ( ... )`` followed by end of line / EOF — a
          definition with a type-parameter list (R729).
        * anything else — in particular a COMMA after the name, which is how a
          ``TYPE`` output statement's output-item list continues
          (F2018 12.6.2) — is NOT a definition.
        """
        i = self.pos + 1
        toks = self.tokens
        if i >= len(toks):
            return False
        # ``TYPE, attr, attr :: name`` — the list ends at ``::``.
        if toks[i].kind == TokenKind.DELIMITER and toks[i].value == ",":
            j = i
            while j < len(toks):
                t = toks[j]
                if _ends_statement(t):
                    return False
                if t.kind == TokenKind.DELIMITER and t.value == "::":
                    return True
                j += 1
            return False
        # ``TYPE name`` / ``TYPE name(k)``: the name, an optional parameter
        # list, then the end of the header.
        if toks[i].kind == TokenKind.DELIMITER and toks[i].value == "(":
            return False          # TYPE(...) is the declaration statement
        j = i + 1
        if j < len(toks) and toks[j].kind == TokenKind.DELIMITER \
                and toks[j].value == "(":
            depth = 0
            while j < len(toks):
                t = toks[j]
                if _ends_statement(t):
                    return False
                if t.kind == TokenKind.DELIMITER and t.value == "(":
                    depth += 1
                elif t.kind == TokenKind.DELIMITER and t.value == ")":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                j += 1
        if j >= len(toks):
            return True
        # A statement ends at the newline OR at ``;`` (F2018 6.3.3.1), so a
        # header written on one line — ``TYPE odbase ; INTEGER :: value ;
        # END TYPE`` — is complete at its name.  Reading only the newline as an
        # end made this predicate answer FALSE, so the whole definition fell
        # through to ``parse_statement``, which read ``TYPE`` as a *type spec*
        # and ``odbase`` as a variable name: the block vanished, the module
        # carried a variable whose base type was the literal string ``TYPE``
        # (type_mapping E013), and the module's procedures were never emitted
        # (measured: gap_dg_generic_15's ``TYPE odbase ; INTEGER :: value ;
        # END TYPE``).
        return _ends_statement(toks[j])

    def _parse_type_keyword(self, units: List[ASTNode]) -> None:
        """Parse a TYPE keyword: TYPE :: name ... END TYPE vs TYPE(name) :: v."""
        if self._at_derived_type_def():
            unit = self._try_parse_unit(self.parse_type_block)
            if unit:
                units.append(unit)
        else:
            # TYPE(name) :: var — fall through to parse_statement
            stmt = self.parse_statement()
            self._append_implied_program(stmt, units)

    def _parse_end_keyword(self, units: List[ASTNode],
                           stmt_label: int) -> bool:
        """Parse a top-level END keyword.

        Returns True when the caller should continue (END used as an
        assignment in an implied program), False when it should break
        (a bare top-level END terminates the implied program).
        """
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
                self._append_implied_program(stmt, units)
            else:
                self.advance()
            return True
        self.advance()  # skip END at top level (implied program end)
        return False

    def _parse_dispatch_keyword(self, keyword: str, units: List[ASTNode],
                                stmt_label: int) -> bool:
        """Dispatch a top-level keyword to its unit/statement parser.

        Returns True when the caller should continue the unit loop, and
        False when it should break (a top-level END without assignment
        terminates the implied program).
        """
        if keyword in ("PROGRAM", "SUBROUTINE", "FUNCTION", "MODULE"):
            self._parse_simple_unit_keyword(keyword, units)
        elif keyword == "SUBMODULE":
            # ``SUBMODULE (parent) name`` (F2018 R1417).  Its body holds
            # SEPARATE MODULE PROCEDURE definitions, whose dummy lists and
            # result types are declared by an interface body — in this unit
            # or in an ancestor (15.4.3.2, 15.6.2.5).  The header is where the
            # ancestor is written, so it must be parsed for its own sake: the
            # entity scope a submodule's module procedures are emitted under
            # is the scope that DECLARED them, which for this case is the
            # ancestor module.
            unit = self._try_parse_unit(self.parse_submodule)
            if unit:
                units.append(unit)
        elif keyword in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL",
                       "CHARACTER", "BYTE",
                       "DIMENSION", "COMMON", "PARAMETER",
                       "IMPLICIT", "SAVE", "EXTERNAL", "INTRINSIC", "DATA",
                       "EQUIVALENCE", "POINTER"):
            # Statement in implied program context
            self._parse_implied_stmt_keyword(units)
        elif keyword == "BLOCK":
            self._parse_block_keyword(units)
        elif keyword == "TYPE":
            self._parse_type_keyword(units)
        elif keyword == "END":
            return self._parse_end_keyword(units, stmt_label)
        elif keyword == "CALL":
            self._parse_implied_stmt_keyword(units)
        elif keyword == "CONTAINS":
            # ``[program-stmt] ... CONTAINS ... END`` is ONE program unit
            # (F2018 R1401): the internal-subprogram-part belongs to the
            # program whose body the implied program just collected.  The
            # implied program's statement loop breaks at CONTAINS (see
            # ``_is_unit_boundary``), so the section is parsed here into that
            # unit's ``contains`` list.  Dropping the keyword instead made
            # every internal procedure a SIBLING top-level unit — it lost
            # host association, so a host variable it names was implicitly
            # typed afresh (gap_dg_assignment_1: ``f => t`` took a local REAL
            # ``t`` instead of the program's INTEGER one).
            if units and isinstance(units[-1], (Program, Subroutine, Function)):
                self._parse_contains_section(units[-1])
            else:
                self.advance()
        else:
            stmt = self.parse_statement()
            if stmt is not None:
                self._append_implied_program(stmt, units)
            else:
                self.advance()
        return True

    def _flush_directives(self, units: List[ASTNode]) -> None:
        """Attach buffered top-level directives to the unit that follows.

        A cpp directive is not a Fortran statement, so it says nothing about
        where a unit begins and must not, on its own, start an implied
        program.  LAPACK's 64-bit build prepends ``#include "lapack_64.h"``
        to a file whose next line is ``INTEGER FUNCTION ILADIAG(...)``; read
        as a statement, the directive opened an implied program and the
        FUNCTION header became a malformed declaration named ``functionILADIAG``
        (measured: every declaration in the file lost, ``error[H007]``).

        The unit keeps the directives that PRECEDED it, in order, before its
        own body, so the generated C++ carries them where the source had
        them (``#define``s the following code depends on).  Reached after the
        unit is parsed, the buffered lines go to the first unit that exists.

        A top-level derived-type block is a unit that keeps no ``body`` — its
        contents are ``members``, which the HIR bridge reads as STRUCT FIELDS,
        so a directive parked there would become a phantom member.  Such a
        unit cannot hold them, and they stay buffered for the next unit that
        can; attaching unconditionally raised ``AttributeError`` instead
        (``units[-1].body`` on a ``TypeDeclaration``).
        """
        if not self._pending_directives:
            return
        body = getattr(units[-1], "body", None) if units else None
        if body is None:
            return
        pending, self._pending_directives = self._pending_directives, []
        body[0:0] = pending

    def _flush_trailing_directives(self, units: List[ASTNode]) -> None:
        """Attach directives left over at end-of-file to the last unit.

        A directive is attached to the unit that FOLLOWS it
        (:meth:`_flush_directives`), because that is where the source put it.
        A directive after the LAST unit has no unit to follow, so the buffer
        was discarded when ``parse`` returned and the line vanished from the
        generated C++.

        json-fortran's ``test/jf_test_*.F90`` all end with the ``#endif``
        pairing their leading ``#ifndef INTEGRATED_TESTS``: the closer was
        dropped while the opener was emitted, and the resulting ``.cpp`` was
        ``error: unterminated #ifndef`` (BUILD_FAIL).

        The unit that PRECEDES such a directive is the one it closes, so the
        lines go to its END -- the mirror image of the leading rule.  Held
        there, the file's ``#ifdef``/``#endif`` stream stays balanced inside
        one unit, instead of being split across two units, which is what the
        drop-a-dead-unit gate turns into an orphan ``#endif``
        (``FortranASTToHIRPass.run``).  A file with no unit that can hold a
        body (or no unit at all) still emits nothing: there is nowhere in the
        C++ for the line to go.
        """
        if not self._pending_directives:
            return
        for unit in reversed(units):
            body = getattr(unit, "body", None)
            if body is not None:
                body.extend(self._pending_directives)
                break
        self._pending_directives = []

    def parse(self) -> List[ASTNode]:
        """Parse the token stream into a list of top-level program units."""
        units: List[ASTNode] = []
        while self.parse_next_unit(units):
            pass
        # Whatever is still buffered here sits after the LAST unit: there is
        # no following unit to hand it to, so it belongs to the end of the
        # last one (see `_flush_trailing_directives`).  The adopted main
        # program (below) comes first, so a file-scope type block's directive
        # has the unit it needs.
        units = self._adopt_file_scope_type_blocks(units)
        self._flush_trailing_directives(units)
        return units

    def parse_next_unit(self, units: List[ASTNode]) -> bool:
        """Run one existing top-level grammar production.

        This is the parser's resumable checkpoint boundary: a guarded driver
        may capture :meth:`continuation_checkpoint` after this returns and
        fork only the grammar continuation that remains. The same dispatcher
        remains authoritative for ordinary ``parse()`` calls.
        """
        self.skip_eol()
        if self.peek().kind == TokenKind.EOF:
            return False
        self._production_closed = False

        # Directives are buffered productions and do not open implied units.
        if self.peek().kind == TokenKind.CPP_DIRECTIVE:
            from src.ast_nodes import CppDirective
            self._pending_directives.append(
                CppDirective(text=self.advance().value))
            self._production_closed = True
            return True
        if self.peek().kind == TokenKind.OMP_DIRECTIVE:
            from src.ast_nodes import OmpDirective
            self._pending_directives.append(
                OmpDirective(payload=self.advance().value))
            self._production_closed = True
            return True

        self._reset_unit_state()
        stmt_label = self._parse_top_level_label()
        tok = self.peek()
        if tok.kind != TokenKind.KEYWORD:
            stmt = self.parse_statement()
            if stmt is not None:
                if stmt_label:
                    stmt.label = stmt_label
                self._append_implied_program(stmt, units)
                self._flush_directives(units)
            else:
                self.advance()
            return True

        keyword = tok.value.upper()
        if keyword in ("ELEMENTAL", "PURE", "RECURSIVE", "IMPURE"):
            self._parse_prefix_unit(units)
            self._flush_directives(units)
            return True
        if self._parse_typed_function_header(keyword, units):
            self._flush_directives(units)
            return True

        before = len(units)
        if not self._parse_dispatch_keyword(keyword, units, stmt_label):
            return False
        if len(units) > before:
            self._flush_directives(units)
        return True

    def _adopt_file_scope_type_blocks(self, units: List[ASTNode]) -> List[ASTNode]:
        """Give a file that declares no program unit the main program it implies.

        R1401 spells the main program ``[program-stmt] specification-part
        [execution-part] [internal-subprogram-part] end-program-stmt`` — the
        ``program-stmt`` is OPTIONAL, so a file whose whole content is
        ``TYPE :: t / END TYPE t / END`` is a main program whose specification
        part holds that definition, exactly as ``INTEGER :: n / n = 1 / END``
        already is (``_append_implied_program`` synthesizes that one).  A
        derived-type block is a specification construct, not a program unit,
        so a file consisting only of such blocks declared nothing at all and
        the HIR bridge — whose unit-kind map has no entry for a
        ``TypeDeclaration`` — dropped every unit, leaving the file with no HIR
        and ``error[E040]: No HIR units available`` plus a fallback stub
        (49 of the gcc-15 gap cases are this shape).

        Only a file with NO program unit of its own is rewritten: one that
        declares a PROGRAM / MODULE / SUBROUTINE / FUNCTION / BLOCK DATA keeps
        the units it declared, so a file-scope type block beside them stays
        the separate node it was parsed as and no established shape moves.
        """
        if any(type(u).__name__ in ("Program", "Module", "Submodule",
                                    "Subroutine", "Function", "BlockData")
               for u in units):
            return units
        if not units:
            return units
        prog = Program(name="implied_program", source_file=self.source_file)
        prog.body.extend(units)
        return [prog]

    def _try_parse_unit(self, parse_method: Callable[[], _T]
                        ) -> Optional[_T]:
        """Try parsing a unit; on error, record and skip to EOL.

        Generic in the node type the parse method returns, so a caller
        keeps the concrete type (``Optional[Program]``, ``Optional[
        Subroutine]``, ...) instead of collapsing to the ASTNode base —
        which is what forced an attribute check on every subclass field.
        """
        try:
            return parse_method()
        except ParseError as e:
            self.errors.append(str(e))
            # Emit to DiagnosticCollector if a token context is available
            tok = self.peek()
            self._emit_parse_error(str(e), tok)
            self.skip_to_eol()
            return None

    def _parse_remaining_into_body(self, body: List[ASTNode]) -> None:
        """Parse remaining statements into a body list."""
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            if self._parse_unit_end(body):
                break
            if self._is_unit_boundary():
                break
            if self._parse_type_block_if_decl(body):
                continue

            # Check for LABEL (fixed-format LABEL or free-format INTEGER_LIT)
            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)

            # Check for F90 construct name: "outer: do ..."
            construct_name = self._try_parse_construct_name()

            stmt = self.parse_statement()
            if stmt is not None:
                self._attach_label_and_name(stmt, label, construct_name, body)
                if isinstance(stmt, (list, tuple)):
                    body.extend(stmt)
                else:
                    body.append(stmt)
            else:
                if label:
                    # Labeled END statement (e.g. "99 END PROGRAM name").
                    # parse_statement() doesn't handle END, but the label
                    # needs a target for GOTO.  Create a CONTINUE node to
                    # preserve the label.
                    cont = ASTNode(NodeType.CONTINUE)
                    cont.label = label
                    body.append(cont)
                self.skip_to_eol()

    def _parse_unit_end(self, body: List[ASTNode]) -> bool:
        """Handle an END statement; True when the unit ended (consumed)."""
        if not self.match(TokenKind.KEYWORD, "END"):
            return False
        # Peek: END followed by `=` is a variable assignment ("END = 3"),
        # not an END statement — Fortran allows keywords as variable names.
        saved_pos = self.pos
        self.advance()  # consume END
        while self.peek().kind == TokenKind.EOL:
            self.advance()
        is_assignment = (self.peek().kind == TokenKind.OPERATOR
                         and self.peek().value == "=")
        self.pos = saved_pos
        if is_assignment:
            return False  # fall through to parse_statement
        self.advance()  # consume END
        # WHAT WORD, IF ANY, FOLLOWS END?  Read the SPELLING, not the token
        # kind: Fortran has no reserved words (F2018 5.5.2), so ``CRITICAL``,
        # ``TEAM`` and ``ENUM`` lex as IDENTIFIERs while ``FILE`` and
        # ``PROGRAM`` lex as KEYWORDs — yet all four are members of the same
        # closed END-statement vocabulary (F2018 3.67).  Deciding from the
        # token kind is what made ``END CRITICAL`` end the unit while
        # ``ENDCRITICAL`` did not.
        _nxt = self.peek()
        _word = (_nxt.value.upper()
                 if _nxt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                 else "")
        if _word in _END_STMT_WORDS:
            # ``END BLOCK DATA`` closes a BLOCK DATA program unit — it is not
            # the generic ``END BLOCK`` (which is a BLOCK construct's
            # terminator inside a unit).  Read as the construct form, the
            # block data unit never ended: every following top-level statement
            # was appended to ITS body, so the file's implied main program
            # vanished and the translation unit had no entry point at all
            # (measured: gap_dg_equiv_7, whose 8 units came out with no
            # MAIN__).
            if _word == "BLOCK" and self.pos + 1 < len(self.tokens) \
                    and self.tokens[self.pos + 1].kind == TokenKind.KEYWORD \
                    and self.tokens[self.pos + 1].value.upper() == "DATA":
                self.advance()   # BLOCK
                self.advance()   # DATA
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()  # optional block-data name
                self.skip_to_eol()
                return True
            # The words that close something INSIDE the unit.  `END IF` /
            # `END DO` / `END SELECT` close a CONSTRUCT: without this the
            # keyword was swallowed as if it were the unit type and the
            # function ended right there — zblat1.f's CONTAINS child DXVALS
            # holds an IF block, so its `END IF` ended DXVALS, and the
            # statements after it leaked out as a NEW top-level unit that the
            # emitter named MAIN__ ("redefinition of 'void MAIN__()'").
            #
            # ``FILE`` is here for a different reason: ``END FILE (unit)`` is
            # a DATA TRANSFER statement (F2018 12.5.6.4, R1213) that writes an
            # endfile record.  It is in the END vocabulary and it does NOT end
            # the unit, so the statements after it must stay in the body.
            if _word in _BLOCK_END_KEYWORDS or _word in ("FILE", "CHANGE"):
                self.advance()   # the construct/IO word
                if _word == "CHANGE" and self.peek().kind == TokenKind.KEYWORD \
                        and self.peek().value.upper() == "TEAM":
                    self.advance()   # END CHANGE TEAM
                self.skip_to_eol()
                return False
            # END PROGRAM / END SUBROUTINE / END MODULE / ...
            self.advance()
        if self.peek().kind == TokenKind.IDENTIFIER:
            self.advance()  # optional program name
        self.skip_to_eol()
        while self.peek().kind == TokenKind.IDENTIFIER:
            self.advance()  # stray identifier at unit boundary
        # Drain pending COMMON declarations (cross-unit pollution guard).
        if hasattr(self, '_pending_decls') and self._pending_decls:
            body.extend(self._pending_decls)
            self._pending_decls = []
        self._production_closed = True
        return True

    def _is_unit_boundary(self) -> bool:
        """True when the current token starts CONTAINS or a new program unit."""
        if self.peek().kind != TokenKind.KEYWORD:
            return False
        kw = self.peek().value.upper()
        if kw == "CONTAINS":
            return True
        if kw in ("SUBROUTINE", "FUNCTION", "PROGRAM"):
            return True
        if kw == "MODULE":
            # MODULE name → module statement; MODULE(expr) → array variable.
            saved_p = self.pos
            self.advance()
            after_mod = self.peek() if self.pos < len(self.tokens) else None
            self.pos = saved_p
            return bool(after_mod and after_mod.kind == TokenKind.IDENTIFIER)
        if kw == "BLOCK":
            # Only BLOCK DATA terminates; BLOCK as variable name does not.
            return (self.pos + 1 < len(self.tokens)
                    and self.tokens[self.pos + 1].kind == TokenKind.KEYWORD
                    and self.tokens[self.pos + 1].value.upper() == "DATA")
        return False

    def _parse_type_block_if_decl(self, body: List[ASTNode]) -> bool:
        """Parse a ``TYPE :: name ... END TYPE`` block; True when consumed."""
        if self._at_derived_type_def():
            body.append(self.parse_type_block())
            return True
        return False

    def _attach_label_and_name(self, stmt: ASTNode, label: int,
                               construct_name: str,
                               body: List[ASTNode]) -> None:
        """Attach a statement label and F90 construct name to *stmt*."""
        if label:
            if isinstance(stmt, DoLoop) and stmt.label:
                # Distinct label before a DO: insert a labeled CONTINUE so
                # GOTOs have a target before the loop ("55 DO 56 I = 1, N").
                if stmt.label != label:
                    cont = ASTNode(NodeType.CONTINUE)
                    cont.label = label
                    body.append(cont)
            elif isinstance(stmt, DoLoop):
                # "55 DO I=1,N" — the label sits ON the DO statement, a
                # GOTO target that RESTARTS the loop.  It is a statement
                # label, NOT the loop's terminal label (which the "else"
                # below would conflate it with).
                stmt.stmt_label = label
            else:
                stmt.label = label
        if construct_name and isinstance(stmt, DoLoop):
            stmt.construct_name = construct_name

    def _parse_do_body(self, body: list, end_label: int = 0, *,
                       already_open: bool = False) -> None:
        """Parse a DO body until ENDDO/END DO or a labeled terminal statement."""
        if not already_open:
            self._push_open_construct("DO")
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            if self._parse_do_end_marker():
                break

            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)

            # A LABELED terminator: "130 END DO".  The label is consumed here,
            # so the loop-top ``_parse_do_end_marker`` never sees the END DO
            # keyword and the statement falls through to parse_statement(),
            # which returns None for END — the ``else: skip_to_eol()`` below
            # then swallowed the rest of the unit into this loop body.
            #
            # That is ddrvbd.f:937-941, and it is why the eight svd drivers
            # each failed 1260 checks (70% of all remaining failures):
            #
            #     DO 140 J=1,N          <- outer, end_label 140
            #        DO 130 I=1,N       <- inner, end_label 130
            #           VTSAV(J,I) = A(I,J)
            # 130    END DO             <- consumed by the INNER body
            # 140 END DO                 <- must be consumed by the OUTER body
            #     IF( IINFO.NE.0 ) ...   <- was swallowed into the inner body
            #
            # The label is matched against *this* body's end_label, so each
            # level consumes exactly its own terminator and the enclosing
            # level keeps parsing after it.  Only a genuine END DO qualifies:
            # a labeled CONTINUE terminal statement still goes through
            # parse_statement below (its ``stmt_label`` check terminates the
            # loop while keeping the statement).
            if end_label and label == end_label and self._parse_do_end_marker():
                break

            # Check for F90 construct name: "inner: do ..."
            construct_name = self._try_parse_construct_name()

            stmt = self.parse_statement()
            if stmt is not None:
                self._attach_label_and_name(stmt, label, construct_name, body)
                body.append(stmt)
                # Terminate when we hit the end label, either as a standalone
                # LABEL token or as a nested DO loop's label (e.g. shared-label
                # pattern: "do 20 … do 20 … 20 continue" — the inner DO's label
                # matches the outer loop's termination label).
                stmt_label = getattr(stmt, 'label', 0) or 0
                if end_label and (label == end_label or stmt_label == end_label):
                    self._pop_open_construct("DO")
                    break
            else:
                self.skip_to_eol()

    def _parse_do_end_marker(self) -> bool:
        """Consume ENDDO / END DO; True when the DO body ended."""
        if self.match(TokenKind.KEYWORD, "ENDDO"):
            self.advance()
            self.skip_to_eol()
            self._pop_open_construct("DO")
            return True
        if self.match(TokenKind.KEYWORD, "END"):
            next_val = (self._peek_next_value() or "").upper()
            if next_val == "DO":
                self.advance()
                self.advance()
                self.skip_to_eol()
                self._pop_open_construct("DO")
                return True
            if next_val == "=":
                # END = expr — END is a statement keyword, not a reserved
                # word, so it can be used as a variable name.  This is an
                # assignment inside the DO body, not a loop terminator.
                return False
            # Else: this is the enclosing program unit END — leave it.
            return True
        return False

    # ── Program units ──────────────────────────────────────────

    def _skip_func_prefixes(self) -> Tuple[bool, bool]:
        """Consume ELEMENTAL, PURE, RECURSIVE, IMPURE prefixes before
        FUNCTION/SUBROUTINE.
        Returns (is_elemental, is_pure).  RECURSIVE and IMPURE are consumed
        (the keyword must be skipped) but their flags are inert — neither
        drives codegen.  IMPURE is only ever a prefix (F2018 R1527: ``prefix
        [prefix]`` with IMPURE mutually exclusive with PURE), so it is
        consumed and dropped; leaving it unconsumed made a CONTAINS child's
        whole header line be skipped, and its body became a second implied
        program (V005 duplicate ``implied_program``,
        gfortran.dg/finalize_55.f90's ``impure elemental function elem``).
        """
        is_elemental = False
        is_pure = False
        while self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() in _FUNC_PREFIX_WORDS:
            kw = self.peek().value.upper()
            if kw == "ELEMENTAL":
                is_elemental = True
                self.advance()
            elif kw in ("RECURSIVE", "IMPURE"):
                self.advance()
            else:  # PURE
                is_pure = True
                self.advance()
        return is_elemental, is_pure

    def _parse_bind_c_suffix(self) -> tuple:
        """Parse a trailing ``BIND(C [, NAME=...])`` clause on a definition.

        ``bind`` is lexed as an identifier (not a keyword), e.g.
        ``subroutine c_add(a) bind(C)``.  Returns ``(is_c, c_name)`` and
        consumes the whole clause.  *c_name* is the ``NAME=`` string when the
        clause declares one (the linker symbol), else ``""`` — the emitted
        definition symbol must be the NAME=, not the Fortran identifier.
        """
        if not (self.peek().kind == TokenKind.IDENTIFIER
                and self.peek().value.upper() == "BIND"):
            return (False, "")
        self.advance()  # consume 'bind'
        if not self.match(TokenKind.DELIMITER, "("):
            return (False, "")
        self.advance()
        if not (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and self.peek().value.upper() == "C"):
            # A non-C language-binding is not C interop: consume the clause
            # (as before) and report no BIND(C).
            while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL) \
                    and not self.match(TokenKind.DELIMITER, ")"):
                self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
            return (False, "")
        self.advance()  # C
        c_name = ""
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) \
                    and self.peek().value.upper() == "NAME":
                self.advance()
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()
                    if self.peek().kind == TokenKind.STRING_LIT:
                        c_name = self.advance().value.strip("'\"")
        # Consume up to the closing paren / end of line.
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL) \
                and not self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        self.expect(TokenKind.DELIMITER, ")")
        return (True, c_name)

    def _unit_line(self) -> int:
        """The source line of the program-unit header the cursor is on.

        Stamped onto every unit node (`ASTNode.line`) because a unit, like a
        statement, can sit inside a conditional-compilation branch
        (``#ifdef X`` … ``CONTAINS`` … ``#endif``).  ``branch_scope`` answers
        "does this file's build compile this line?" for statements, and the
        same answer decides whether the unit is part of the program being
        built at all (`src/passes/ast_to_hir.py`).  Without the line the
        answer cannot be put for a unit and a dead branch's procedure is
        converted while its locals are not — H007/H008
        (`gap_preproc_inactive_branch_procedure`).
        """
        return self.peek().line

    def _parse_enum_block(self) -> Optional[ASTNode]:
        """Parse ``ENUM, BIND(C)`` … ``END ENUM`` into an INTEGER PARAMETER deck.

        Every ``ENUMERATOR [::] a, b`` line declares its names with the
        consecutive values 0, 1, 2, … across the whole block (F2018 7.6.3),
        which is exactly a set of INTEGER named constants — so the block is
        lowered to the declaration form every later layer already resolves,
        rather than a new node kind no pass would read.
        """
        from src.ast_nodes import Declaration as _Decl, \
            VariableInfo as _VI, Literal as _Lit
        self.advance()            # ENUM
        self.skip_to_eol()        # ", BIND(C)" and anything else on the line
        self.skip_eol()
        decl = _Decl(var_type="INTEGER", attributes=["PARAMETER"],
                     source_file=self.source_file, line=self._unit_line())
        value = 0
        while self.peek().kind != TokenKind.EOF:
            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD and tok.value.upper() == "END":
                self.advance()
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    self.advance()     # ENUM
                self.skip_to_eol()
                break
            if tok.kind == TokenKind.IDENTIFIER \
                    and tok.value.upper() == "ENUMERATOR":
                self.advance()
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                while self.peek().kind in (TokenKind.IDENTIFIER,
                                           TokenKind.KEYWORD):
                    name = self.advance().value
                    expr = None
                    if self.match(TokenKind.OPERATOR, "="):
                        # ``enumerator :: a = 5`` — that enumerator's value is
                        # the INITIALIZATION EXPRESSION (F2018 7.6.3), and the
                        # next one continues from it.
                        self.advance()
                        expr = self.parse_expression()
                        folded = (self._eval_param_expr(expr)
                                  if expr is not None else None)
                        if isinstance(expr, _Lit) \
                                and expr.lit_type == "INTEGER":
                            try:
                                folded = int(expr.value)
                            except (TypeError, ValueError):
                                folded = None
                        if folded is not None:
                            value = folded
                    initializer = (expr if expr is not None else
                                   _Lit(value=value, lit_type="INTEGER"))
                    decl.variables.append(
                        _VI(name=name, initial_value=initializer))
                    self._record_param_value(name, value)
                    value += 1
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        continue
                    break
            self.skip_to_eol()
            self.skip_eol()
        return decl

    def parse_program(self) -> Program:
        """Parse PROGRAM name ... END PROGRAM (with optional CONTAINS)."""
        line = self._unit_line()
        self.advance()  # PROGRAM
        name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value
        self.skip_eol()

        prog = Program(name=name, source_file=self.source_file, line=line)
        self._parse_remaining_into_body(prog.body)
        self._parse_contains_section(prog)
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
        """Parse SUBROUTINE name(params) ... with CONTAINS subprograms."""
        line = self._unit_line()
        self.advance()  # SUBROUTINE
        name = self._read_spaced_name()
        if not name:
            raise ParseError("Expected subroutine name", self.peek())
        params, alt_returns = self._parse_subroutine_params()

        is_bind_c, bind_c_name = self._parse_bind_c_suffix()

        self.skip_eol()

        sub = Subroutine(name=name, params=params, alternate_returns=alt_returns,
                        source_file=self.source_file, is_bind_c=is_bind_c,
                        bind_c_name=bind_c_name, line=line)
        self._parse_remaining_into_body(sub.body)
        self._parse_contains_section(sub)
        self._extract_entries(sub)
        return sub

    def _parse_subroutine_params(self) -> tuple:
        """Parse a SUBROUTINE parameter list (with alternate returns)."""
        # One dict per dummy: {"type": "variable", "name": ...} or
        # {"type": "alt_return", "index": N} (the raw parse.json shape that
        # later passes consume, NOT a VariableInfo).
        params: List[Dict[str, Any]] = []
        alt_returns = self._guarded_alt_return_offset
        if not self.match(TokenKind.DELIMITER, "("):
            return params, alt_returns
        self.advance()
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.match(TokenKind.GUARDED_FIELD_VALUE):
                marker = self.advance().value
                if marker not in self._guarded_field_values:
                    raise ParseError("Unknown guarded dummy-list field value", self.peek())
                params.append(self._guarded_field_values[marker])  # type: ignore[arg-type]
                alt_returns = max(
                    alt_returns, self._guarded_alt_return_counts.get(marker, alt_returns))
            elif self.match(TokenKind.OPERATOR, "*"):
                self.advance()
                alt_returns += 1
                params.append({"type": "alt_return", "index": alt_returns})
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                # Fortran ignores spaces inside names ("A OR B" == "AORB");
                # merge the spaced dummy-argument name like every other
                # identifier-semantics path (parse_call, declarations).
                params.append({"type": "variable",
                               "name": self._read_spaced_name()})
            elif self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            else:
                break
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        return params, alt_returns

    def _extract_entries(self, unit: _PrefixFlags) -> None:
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
        new_body: List[ASTNode] = []
        # ENTRY statements parse as is_entry Subroutine nodes.  The scan is
        # called once before and once after the CONTAINS section (an ENTRY
        # may follow the contained procedures), and each call consumes the
        # entries it finds from the body — so the list ACCUMULATES.  Starting
        # a fresh list here made the second call discard every entry the
        # first one had already removed from the body, and the unit emitted
        # no wrapper at all (measured: gap_dg_parent_result_ref_3's
        # ``undefined reference to 'g_'``).
        entries: List[Subroutine] = list(
            getattr(unit, 'entries', None) or [])
        i = 0
        while i < len(body):
            stmt = body[i]
            if isinstance(stmt, Subroutine) and stmt.name and stmt.is_entry:
                stmt.body_pos = i
                if self._entry_has_params(stmt):
                    # Entry WITH params: extract trailing body statements into
                    # the entry body, but keep them in the parent too so
                    # fall-through from the main entry point works correctly.
                    entry_body, i = self._collect_entry_body(body, i)
                    stmt.body = entry_body
                    new_body.extend(entry_body)
                else:
                    i += 1
                entries.append(stmt)
            else:
                new_body.append(stmt)
                i += 1
        unit.body = new_body
        unit.entries = entries

    def _entry_has_params(self, stmt: Subroutine) -> bool:
        """True if an ENTRY statement declares real (non-alt-return) params."""
        return bool(stmt.params and any(
            p.get("type") != "alt_return" for p in stmt.params))

    def _collect_entry_body(self, body: List[ASTNode],
                            i: int) -> Tuple[List[ASTNode], int]:
        """Collect an ENTRY's trailing statements (until next entry/label)."""
        entry_body = []
        i += 1
        while i < len(body):
            next_stmt = body[i]
            if isinstance(next_stmt, Subroutine) and next_stmt.name \
                    and next_stmt.is_entry:
                break
            if hasattr(next_stmt, 'label') and next_stmt.label \
                    and not isinstance(next_stmt, Format):
                break
            entry_body.append(next_stmt)
            i += 1
        return entry_body, i

    def parse_function(self) -> Function:
        """Parse FUNCTION [type-prefix] name(params) [RESULT(name)]."""
        line = self._unit_line()
        self.advance()  # FUNCTION

        # Handle type prefix: INTEGER FUNCTION, REAL FUNCTION, etc.
        #
        # A token spelled like a type keyword is the RETURN TYPE only when a
        # function NAME follows it.  ``FUNCTION INTEGER F(x)`` is typed;
        # ``FUNCTION DOUBLE (x)`` names the function ``double`` — the token
        # IS the identifier, spelled the same way.  Deciding by the spelling
        # alone ate the name and the unit was emitted nameless, which the HIR
        # bridge refuses (H001) — gfortran.dg/char_result_3.f90's
        # ``pure elemental function double (x)``, and the same shape in
        # char_result_1/2/4.
        return_type = ""
        if self.peek().value.upper() in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION",
                                          "COMPLEX", "LOGICAL", "CHARACTER", "BYTE") \
                and self._type_keyword_is_prefix():
            return_type = self._normalize_double_type(self.advance().value.upper())

        name, params, result_name = self._parse_function_name_params()

        is_bind_c, bind_c_name = self._parse_bind_c_suffix()

        self.skip_eol()

        func = Function(name=name, params=params, return_type=return_type,
                       source_file=self.source_file, result_name=result_name,
                       is_bind_c=is_bind_c, bind_c_name=bind_c_name, line=line)
        self._parse_remaining_into_body(func.body)
        self._extract_entries(func)
        if self._parse_contains_section(func):
            self._extract_entries(func)
        return func

    def _parse_typed_function(self) -> Function:
        """Parse a FUNCTION with a type prefix, e.g., CHARACTER*4 FUNCTION name(args)."""
        selector_slot_start = len(getattr(self, "_native_type_selector_slots", ()))
        line = self._unit_line()
        # Cursor is at the type keyword (CHARACTER, INTEGER, REAL, etc.)
        return_type = self.advance().value.upper()  # e.g., "CHARACTER"
        return_type = self._normalize_double_type(return_type)
        char_spec = None
        return_kind_name = ""
        return_kind_inquiry = ""
        if return_type in ("TYPE", "CLASS") and self.match(
                TokenKind.DELIMITER, "("):
            # Derived-type result: ``type(t) function f()`` / ``class(t) ...``.
            # Normalized to the ``TYPE(name)`` spelling a declaration of the
            # same result carries (see ``parse_declaration``) — the NAMED type
            # is what the result's components resolve against, and it is
            # reached through the same authority either way.  The type-spec
            # has no ``*kind`` / ``*len`` suffix form, so the suffix parse is
            # skipped rather than allowed to read ``(t)`` as a kind selector.
            self.advance()  # '('
            type_name = ""
            if self.peek().kind == TokenKind.IDENTIFIER:
                type_name = self.advance().value
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
            return_type = f"TYPE({type_name})"
            return_kind, return_length = 0, 0
        else:
            # ``CHARACTER(LEN=...)`` is a length SPECIFIER, not a kind
            # selector: the same specifier a declaration carries, parsed by
            # the same routine.  Only the ``*n`` form is a return-type
            # suffix; leaving the parenthesized form to it made the header
            # unparseable (the cursor still sat on ``(`` when FUNCTION was
            # expected), so the header was dropped and the body surfaced as
            # a second implied program (V005 / H007).
            if return_type == "CHARACTER" \
                    and self.match(TokenKind.DELIMITER, "("):
                char_spec = self._parse_character_length("CHARACTER")
            return_kind, return_length = (0, 0) if char_spec is not None \
                else self._parse_return_type_suffix(return_type)
            # ``REAL(KIND=8) FUNCTION`` / ``integer(kind=kt) function``: a
            # parenthesized KIND selector on a typed function header.  The
            # parser folds a literal / KIND() inquiry; a SYMBOLIC selector
            # (``kind=kt``) cannot be folded before the unit's own PARAMETER
            # table and the USE imports exist, so it rides to the result
            # DECLARATION exactly as a symbolic kind on a variable does.
            if char_spec is None and return_kind == 0 \
                    and self.match(TokenKind.DELIMITER, "("):
                return_kind, return_kind_name, return_kind_inquiry, _ = \
                    self._parse_type_kind(return_type)
        # F2018 R1528: a prefix-spec may also FOLLOW the type-spec
        # (``integer pure function f(x)``).  The dispatch reaches this
        # routine because its look-ahead found FUNCTION on the line, but
        # that look-ahead skips these tokens — without consuming them here
        # the header parse expected FUNCTION and raised, dropping the whole
        # header and turning the body into an implied program (H007 on the
        # function's own name, gcc's char_result_7).
        is_elemental, is_pure = self._skip_func_prefixes()
        name, params, result_name = self._parse_function_header()
        # F2018 R1528 puts the language-binding suffix AFTER the name and its
        # dummy list, on a TYPED header exactly as on an untyped one:
        # ``integer function other() bind(C, name="bar")``.  Only the untyped
        # path parsed it, so every typed BIND(C) definition lost the
        # attribute — it was emitted under the Fortran-mangled symbol while
        # its own call sites (and any C caller) used the C name, and a
        # NAME= clause was dropped entirely (measured:
        # gap_dg_binding_label_tests_23's ``bar`` was not declared).
        is_bind_c, bind_c_name = self._parse_bind_c_suffix()

        func = Function(name=name, params=params, return_type=return_type,
                       return_kind=return_kind, source_file=self.source_file,
                       result_name=result_name, line=line,
                       is_bind_c=is_bind_c, bind_c_name=bind_c_name)
        selector_slots = getattr(self, "_native_type_selector_slots", None)
        if selector_slots is not None:
            from src.parser.production_values import SelectorResultKind
            for index in range(selector_slot_start, len(selector_slots)):
                field_key = (
                    "return_length_selector"
                    if selector_slots[index].native_result.selector
                    is SelectorResultKind.CHARACTER_LENGTH
                    else "return_kind_selector")
                selector_slots[index] = replace(
                    selector_slots[index], owner=func,
                    field_key=field_key)
        func.is_elemental = is_elemental
        func.is_pure = is_pure
        # Store character length if applicable
        if return_length > 0:
            func.return_type = f"CHARACTER*{return_length}"
        elif return_length == -1:
            func.return_type = "CHARACTER*(*)"
        elif char_spec is not None:
            # ``character(len=X) function f(...)`` states the RESULT
            # variable's declared type.  Desugar it into that declaration,
            # which is the shape every later layer already resolves: the HIR
            # bridge derives an untyped header's result type from a body
            # declaration for the result name, and CharLenResolutionPass
            # follows that declaration's symbolic / ``LEN(...)`` length
            # markers.  Encoding the length in the header string instead
            # would need a second copy of both rules, and could not state a
            # non-literal length at all.
            (length, length_name, length_inquiry,
             length_expr, char_kind, _char_kind_name) = char_spec
            from src.ast_nodes import Declaration as _Decl, \
                VariableInfo as _VarInfo
            rdecl = _Decl(var_type="CHARACTER", kind=char_kind,
                          length=length if length > 0 else 0,
                          length_name=length_name,
                          length_inquiry=length_inquiry,
                          length_expr=length_expr,
                          length_deferred=(length == -2),
                          source_file=self.source_file, line=line)
            rdecl.variables = [_VarInfo(
                name=result_name or name,
                char_len=length if length != 0 else 0)]
            self._populate_fortran_types(rdecl, "CHARACTER", char_kind,
                                         rdecl.length)
            func.body.insert(0, rdecl)
            func.return_type = ""
        elif return_kind_name:
            # A SYMBOLIC kind selector on the header's type spec.  Same
            # desugaring, same reason: ``Declaration.kind_name`` is the
            # marker KindResolutionPass follows (it also keeps
            # ``hu.return_type`` in step with the re-typed result), while
            # ``Function.return_kind`` is an integer and cannot carry a name.
            from src.ast_nodes import Declaration as _Decl, \
                VariableInfo as _VarInfo
            rdecl = _Decl(var_type=return_type, kind=0,
                          kind_name=return_kind_name,
                          kind_inquiry=return_kind_inquiry,
                          source_file=self.source_file, line=line)
            rdecl.variables = [_VarInfo(name=result_name or name)]
            self._populate_fortran_types(rdecl, return_type, 0, 0)
            func.body.insert(0, rdecl)
            func.return_type = ""
        self._parse_remaining_into_body(func.body)
        self._parse_contains_section(func)
        return func

    def _parse_return_type_suffix(self, return_type: str) -> tuple:
        """Parse ``*n`` / ``*(*)`` / ``*(N)`` return-type suffixes."""
        if return_type == "CHARACTER":
            if (self.match(TokenKind.OPERATOR, "*")
                    or self.match(TokenKind.DELIMITER, "(")):
                character = self._parse_character_length("CHARACTER")
                # The wrapper preserves symbolic/expression length syntax in
                # the source selector slot; this legacy return-type pair only
                # carries the ordinary integer and kind compatibility fields.
                return character[4], character[0]
            return 0, 0
        return_kind = 0
        return_length = 0
        if not (self.peek().kind == TokenKind.OPERATOR
                and self.peek().value == "*"):
            # ``CHARACTER(len=20) FUNCTION f(...)`` — the PARENTHESIZED
            # type-spec suffix.  A declaration has always parsed this
            # spelling (``_parse_paren_length``); the typed-function header
            # did not, so the ``(`` was handed to the function-name parser
            # and the header was rejected ("Expected FUNCTION after type
            # prefix"), leaving the procedure body to leak out as a second
            # implied program (V005; gfortran.dg/achar_4.f90).  CHARACTER is
            # the only intrinsic whose parenthesized suffix is a type
            # parameter here — ``TYPE(t)`` / ``CLASS(t)`` are consumed by the
            # caller — and the length/kind come from that ONE parser, so a
            # folded literal, ``LEN(sym)`` and ``KIND=`` mean the same thing
            # in a result type as in a declaration.
            if return_type == "CHARACTER":
                paren = self._parse_paren_length()
                if paren is not None:
                    char_len, char_kind = paren[0], paren[4]
                    return char_kind, char_len
            return return_kind, return_length
        self.advance()  # skip *
        if self.peek().kind == TokenKind.INTEGER_LIT:
            val = int(self.advance().value)
            if return_type == "CHARACTER":
                return_length = val
            else:
                return_kind = star_suffix_kind(return_type, val)
        elif self.match(TokenKind.DELIMITER, "("):
            self.advance()
            if self.match(TokenKind.OPERATOR, "*"):
                self.advance()  # assumed length
                if return_type == "CHARACTER":
                    return_length = -1
            elif self.peek().kind == TokenKind.INTEGER_LIT:
                val = int(self.advance().value)
                if return_type == "CHARACTER":
                    return_length = val
                else:
                    return_kind = star_suffix_kind(return_type, val)
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
        return return_kind, return_length

    def _type_keyword_is_prefix(self) -> bool:
        """Is the type keyword at the cursor a return TYPE, not the NAME?

        The cursor is on the keyword.  Its optional type-spec suffix
        (``*n`` for INTEGER*4, or a parenthesized ``(kind=N)`` / ``(N)``) is
        skipped, and the token after it decides: an identifier or keyword is
        the function NAME, so the leading keyword was the return type; a
        ``(`` is the dummy list of a function NAMED after the type keyword
        (``FUNCTION DOUBLE (x)``), so it was not.

        The cursor is left where it was: the caller consumes the keyword
        itself.  This is the same question ``_at_derived_type_def`` asks of
        the token after ``TYPE``, and the same one
        ``_parse_typed_function_header`` answers by finding a later FUNCTION
        on the line.
        """
        save = self.pos
        self.advance()  # the type keyword
        if self.match(TokenKind.OPERATOR, "*"):
            self.advance()
            if self.peek().kind == TokenKind.INTEGER_LIT:
                self.advance()
        elif self.match(TokenKind.DELIMITER, "("):
            depth = 0
            while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                if self.match(TokenKind.DELIMITER, "("):
                    depth += 1
                elif self.match(TokenKind.DELIMITER, ")"):
                    depth -= 1
                    self.advance()
                    if depth <= 0:
                        break
                    continue
                self.advance()
        nxt = self.peek()
        self.pos = save
        return nxt.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)

    def _parse_function_header(self) -> tuple:
        """Parse ``FUNCTION name(params) [RESULT(name)]`` after a type prefix."""
        if not (self.peek().kind == TokenKind.KEYWORD
                and self.peek().value.upper() == "FUNCTION"):
            raise ParseError("Expected FUNCTION after type prefix", self.peek())
        self.advance()  # skip FUNCTION
        name, params, result_name = self._parse_function_name_params()
        self.skip_eol()
        return name, params, result_name

    def _parse_function_name_params(self) -> tuple:
        """Parse ``name(params) [RESULT(name)]`` after the FUNCTION keyword."""
        name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value
        params = []
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.match(TokenKind.GUARDED_FIELD_VALUE):
                    marker = self.advance().value
                    if marker not in self._guarded_field_values:
                        raise ParseError("Unknown guarded dummy-list field value", self.peek())
                    params.append(self._guarded_field_values[marker])
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    params.append({"type": "variable",
                                   "name": self._read_spaced_name()})
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
        result_name = ""
        if self.match(TokenKind.KEYWORD, "RESULT"):
            self.advance()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                # A RESULT name is an ordinary IDENTIFIER, and Fortran has no
                # reserved words (F2018 6.3.2): ``RESULT(out)`` names the
                # result ``out`` even though OUT also spells an INTENT
                # specifier, so the lexer's KEYWORD classification must not
                # decide this.  Reading only IDENTIFIER left the name empty AND
                # the ``(out)`` tokens unconsumed, so they leaked into the body
                # as a stray expression and the function's result variable
                # never matched its own declaration — the return type then fell
                # through to the implicit default (measured:
                # gap_dg_elemental_function_5's ``elemental function
                # add_derived(x, y) result(out)``, emitted ``f2c_r4`` for an
                # INTEGER result, so the caller read garbage).
                #
                # The ENTRY clause's RESULT parser has always accepted both
                # kinds; this is the same rule at the FUNCTION header, not a
                # second one.
                if self.peek().kind in (TokenKind.IDENTIFIER,
                                        TokenKind.KEYWORD):
                    result_name = self.advance().value
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
        return name, params, result_name

    def _apply_prefix_flags(self, child: _PrefixFlags, is_elemental: bool,
                            is_pure: bool) -> None:
        """Apply ELEMENTAL/PURE prefix flags to a parsed unit.

        Only SUBROUTINE/FUNCTION declare these flags, so the parameter is
        that union (every caller passes one of the two).
        """
        # The prefix may be written on either side of the type-spec (F2018
        # R1527/R1528: ``type(t) elemental function f`` and ``elemental
        # type(t) function f`` are one declaration), so the child may already
        # carry the flag from its OWN parse — OR, never overwrite.  Assigning
        # dropped the flag for the first spelling, and an ELEMENTAL function
        # then took the scalar-call expansion (measured:
        # gap_dg_where_operator_assign_1's ``iaef``).
        child.is_elemental = child.is_elemental or is_elemental
        child.is_pure = child.is_pure or is_pure

    def _parse_contains_section(self, func: _HasContains) -> bool:
        """Parse an F90 CONTAINS section; returns True when one was present.

        Called with a PROGRAM, SUBROUTINE or FUNCTION — the three units that
        may host CONTAINS.
        """
        if not (self.peek().kind == TokenKind.KEYWORD
                and self.peek().value.upper() == "CONTAINS"):
            return False
        self.advance()
        self.skip_to_eol()
        self.skip_eol()
        while self.peek().kind not in (TokenKind.EOF,):
            # `END IF` / `END DO` inside a contained procedure close a
            # CONSTRUCT, not the CONTAINS section.  Breaking on the bare `END`
            # keyword truncated the section at the first `END IF` and left the
            # child's remaining statements to be parsed as a new top-level
            # unit (the second MAIN__).
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "END" \
                    and not (self.pos + 1 < len(self.tokens)
                             and self.tokens[self.pos + 1].kind
                             == TokenKind.KEYWORD
                             and self.tokens[self.pos + 1].value.upper()
                             in _BLOCK_END_KEYWORDS):
                break
            if self.peek().kind == TokenKind.CPP_DIRECTIVE:
                from src.ast_nodes import CppDirective as _CppDirective
                func.body.append(_CppDirective(text=self.peek().value))
                self.advance()
                self.skip_to_eol()
                self.skip_eol()
                continue
            if self.peek().kind == TokenKind.OMP_DIRECTIVE:
                from src.ast_nodes import OmpDirective as _OmpDirective
                func.body.append(_OmpDirective(payload=self.peek().value))
                self.advance()
                self.skip_to_eol()
                self.skip_eol()
                continue
            if self.peek().kind != TokenKind.KEYWORD:
                self.skip_to_eol()
                self.skip_eol()
                continue
            self._parse_one_contained(func)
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
        return True

    def _parse_one_contained(self, func: _HasContains) -> None:
        """Parse one CONTAINS subprogram (or skip its line) into *func*.

        ``func`` is whatever hosts the CONTAINS section (a Program,
        Subroutine or Function); only its ``contains`` list is written.

        Entering the child marks every constant currently visible as
        HOST-associated, and leaving restores the host's own view: a name the
        child declares becomes its own again (``_record_param_value``), and a
        name it only inherits must not be folded into the child's
        declarations (see ``_param_value``).
        """
        _outer_host = self._host_param_names
        self._host_param_names = set(self._param_values)
        try:
            self._parse_one_contained_body(func)
        finally:
            self._host_param_names = _outer_host

    def _parse_one_contained_body(self, func: _HasContains) -> None:
        is_elemental, is_pure = self._skip_func_prefixes()
        if self.peek().kind != TokenKind.KEYWORD:
            return  # stray token after prefixes — loop re-checks
        kw = self.peek().value.upper()
        # Each branch parses a DIFFERENT unit type; ``child`` is the union of
        # what _apply_prefix_flags accepts, not one branch's type.
        child: _PrefixFlags
        if kw == "SUBROUTINE":
            child = self.parse_subroutine()
            self._apply_prefix_flags(child, is_elemental, is_pure)
            func.contains.append(child)
            self.skip_eol()
            return
        if kw == "FUNCTION":
            child = self.parse_function()
            self._apply_prefix_flags(child, is_elemental, is_pure)
            func.contains.append(child)
            self.skip_eol()
            return
        if kw == "MODULE" and self.pos + 1 < len(self.tokens) \
                and self.tokens[self.pos + 1].kind == TokenKind.KEYWORD \
                and self.tokens[self.pos + 1].value.upper() == "PROCEDURE":
            # ``MODULE PROCEDURE name ... END PROCEDURE`` (F2018 R1544/R1545):
            # a submodule-style SEPARATE MODULE PROCEDURE body.  Its dummy
            # list and result type are stated by the INTERFACE block that
            # declared it (15.4.3.2), which precedes CONTAINS in the same
            # module, so the header is reconstructed from there rather than
            # left to be skipped — an unparsed body dropped the procedure and
            # every reference to it stayed unresolved (gap_dg_module_procedure_6).
            _mod_child: Optional[_PrefixFlags] = \
                self._parse_module_procedure_body(func)
            if _mod_child is not None:
                self._apply_prefix_flags(_mod_child, is_elemental, is_pure)
                func.contains.append(_mod_child)
            self.skip_eol()
            return
        if kw in _CONTAINS_TYPE_KEYWORDS:
            save = self.pos
            # A type prefix can be TWO words: DOUBLE PRECISION FUNCTION,
            # DOUBLE COMPLEX FUNCTION (and the unspaced DOUBLEPRECISION).
            # Checking only the token right after the type keyword read
            # `DOUBLE PRECISION FUNCTION INNER(...)` as something that is not a
            # function, so the whole child was skipped line by line and its
            # body leaked into the ENCLOSING unit — zblat1.f's CONTAINS child
            # is exactly `DOUBLE PRECISION FUNCTION DXVALS`, and the leak was
            # emitted as a second MAIN__ (12 lines across zblat1/dblat1).
            is_func = False
            _scan = self.pos + 1
            while _scan < len(self.tokens):
                _t = self.tokens[_scan]
                if _t.kind == TokenKind.KEYWORD \
                        and _t.value.upper() == "FUNCTION":
                    is_func = True
                    break
                if _t.kind == TokenKind.KEYWORD \
                        and _t.value.upper() in ("PRECISION", "COMPLEX"):
                    _scan += 1
                    continue
                if _t.kind == TokenKind.KEYWORD \
                        and _t.value.upper() in _FUNC_PREFIX_WORDS:
                    # A prefix-spec may follow the type-spec (F2018 R1528:
                    # ``logical pure function f()``).  Stopping at PURE made
                    # the header unrecognisable, so the whole child was
                    # skipped and its body — and the function — vanished
                    # (measured: gap_dg_short_circuiting's ``pure_check``
                    # linked as an external nothing defines).
                    _scan += 1
                    continue
                if _t.kind == TokenKind.DELIMITER and _t.value == "(":
                    # A KIND (or CHARACTER LENGTH) specifier between the type
                    # keyword and FUNCTION: ``pure real(dp) function add``.
                    # The same skip ``_parse_prefix_unit`` and
                    # ``_parse_module_contains`` perform; without it the
                    # header was not recognized, the child was skipped line by
                    # line and its body leaked into the ENCLOSING unit (the
                    # contained function then had no symbol at all).
                    _depth = 0
                    while _scan < len(self.tokens):
                        _tk = self.tokens[_scan]
                        if _tk.kind == TokenKind.DELIMITER:
                            if _tk.value == "(":
                                _depth += 1
                            elif _tk.value == ")":
                                _depth -= 1
                        _scan += 1
                        if _depth <= 0:
                            break
                    continue
                break
            self.pos = save
            if is_func:
                child = self._parse_typed_function()
                self._apply_prefix_flags(child, is_elemental, is_pure)
                func.contains.append(child)
                self.skip_eol()
            else:
                self.advance()
                self.skip_to_eol()
                self.skip_eol()
            return
        self.advance()
        self.skip_to_eol()
        self.skip_eol()

    def parse_block_data(self) -> BlockData:
        line = self._unit_line()
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        self.skip_eol()

        bd = BlockData(name=name, source_file=self.source_file, line=line)
        self._parse_remaining_into_body(bd.body)
        return bd

    def _parse_module_end(self) -> bool:
        """Parse a module-level END; True when the module terminates.

        Handles ``END`` vs ``END INTERFACE/TYPE/IF/...`` — block-end
        keywords do NOT terminate the module.
        """
        if not self.match(TokenKind.KEYWORD, "END"):
            return False
        self.advance()
        # END INTERFACE / END TYPE / END IF / ... — not the module end.
        # (FUNCTION/SUBROUTINE are listed here too: `END FUNCTION` at this
        # point is a contained procedure's end, not the module's.)
        if self.peek().kind == TokenKind.KEYWORD and (
                self.peek().value.upper() in _BLOCK_END_KEYWORDS
                or self.peek().value.upper() in ("FUNCTION", "SUBROUTINE")):
            self.advance()
            self.skip_to_eol()
            return False
        if self.peek().kind == TokenKind.KEYWORD:
            self.advance()
        if self.peek().kind == TokenKind.IDENTIFIER:
            self.advance()
        self.skip_to_eol()
        while self.peek().kind == TokenKind.IDENTIFIER:
            self.advance()
        self._production_closed = True
        return True

    def _parse_module_contains(self, mod: Union[Module, Submodule]) -> None:
        """Parse a MODULE's CONTAINS section into *mod*.

        Each subprogram is recognized by ``_parse_one_contained`` — the SAME
        recognizer a PROGRAM/SUBROUTINE/FUNCTION's CONTAINS section uses.  The
        private copy this replaces knew only ``SUBROUTINE`` / ``FUNCTION`` and
        the INTRINSIC type prefixes, and it ended the whole section at the
        first ``END`` it met while skipping lines: a ``type(t) function
        f(...)`` header was not recognized, so its lines were skipped one at a
        time and the ``END FUNCTION`` that followed terminated the module's
        CONTAINS — every later module procedure was dropped and the remaining
        statements leaked into the module's own body
        (gap_dg_finalize_56, gap_dg_deferred_character_28).
        """
        self.advance()  # consume CONTAINS
        self.skip_to_eol()
        self.skip_eol()
        while self.peek().kind not in (TokenKind.EOF,):
            # Only the module's own END closes the section.  ``END IF`` /
            # ``END DO`` / ``END PROCEDURE`` close a CONSTRUCT (or a
            # subprogram this parser does not model), not the CONTAINS — the
            # same test ``_parse_contains_section`` makes.
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "END" \
                    and not (self.pos + 1 < len(self.tokens)
                             and self.tokens[self.pos + 1].kind
                             == TokenKind.KEYWORD
                             and self.tokens[self.pos + 1].value.upper()
                             in _BLOCK_END_KEYWORDS):
                break
            if self.peek().kind == TokenKind.CPP_DIRECTIVE:
                from src.ast_nodes import CppDirective as _CppDirective
                mod.body.append(_CppDirective(text=self.peek().value))
                self.advance()
                self.skip_to_eol()
                self.skip_eol()
                continue
            if self.peek().kind == TokenKind.OMP_DIRECTIVE:
                from src.ast_nodes import OmpDirective as _OmpDirective
                mod.body.append(_OmpDirective(payload=self.peek().value))
                self.advance()
                self.skip_to_eol()
                self.skip_eol()
                continue
            if self.peek().kind != TokenKind.KEYWORD:
                self.skip_to_eol()
                self.skip_eol()
                continue
            self._parse_one_contained(mod)

    def _parse_module_procedure_body(
            self, host: ASTNode) -> Optional[_PrefixFlags]:
        """Parse a ``MODULE PROCEDURE name ... END PROCEDURE`` body (R1544).

        This is the SEPARATE MODULE PROCEDURE form.  Its dummy list, their
        declarations and the result type are stated by the interface block
        that declared it (F2018 15.4.3.2).  WHICH interface that is depends on
        where the procedure is implemented:

        * in a MODULE — the block is in that module's own specification part;
        * in a SUBMODULE — the block may be in this submodule's specification
          part, OR IN ANY OF ITS ANCESTORS (15.4.3.2 / 15.6.2.5; a submodule
          may implement a module procedure its ancestor module declared).  The
          chain is the one the SUBMODULE statements spell: parent submodule
          first, then that one's parent, ... then the ancestor MODULE.

        Both cases are searched here, in that order, so the separate module
        procedure's header is reconstructed from the interface that really
        declares it rather than left empty.  Searching only the containing
        unit's body — the old behaviour — found nothing for the ancestor case,
        so the procedure came out with NO dummies: its ``x`` became a fresh
        local instead of the caller's argument (gap_dg_pure_formal_proc_4).

        A body whose interface cannot be found is still parsed as a
        SUBROUTINE, so the executable statements are converted instead of
        being dropped.

        Returns the parsed unit, or None when the header names nothing.
        """
        line = self._unit_line()
        self.advance()  # MODULE
        self.advance()  # PROCEDURE
        name = self._read_spaced_name()
        if not name:
            return None
        low = name.lower()

        # The interface that declared this procedure: a MODULE SUBROUTINE /
        # MODULE FUNCTION body inside an INTERFACE block.  Its dummy ORDER and
        # result type are the declaration (a separate module procedure body
        # writes neither), and the SCOPE that declares it is the scope the
        # procedure's linker symbol is mangled with — so the owner travels
        # with the reconstruction.
        params: List[Dict[str, Any]] = []
        is_func = False
        ret_type = ""
        result_name = ""
        dummy_decls: List[ASTNode] = []
        decl_owner: Optional[ASTNode] = None
        for owner, stmt in self._module_procedure_interfaces(host, low):
            order = (stmt.proc_params or {}).get(low)
            if order is None:
                continue
            decl_owner = owner
            params = [{"type": "variable", "name": d}
                      for d, _attrs in order]
            ret_type = (stmt.proc_return_types or {}).get(low, "")
            result_name = (stmt.proc_result_names or {}).get(low, "")
            is_func = bool(ret_type)
            # F2018 15.4.3.2: the interface body IS the procedure's
            # declaration.  A separate module procedure writes neither its
            # dummy list nor their declarations, so the declarations recorded
            # on the interface are what the body's references to them resolve
            # against — injected here as the specification part the body is
            # entitled to.
            ptypes = (stmt.proc_param_types or {}).get(low, {})
            pranks = (stmt.proc_param_ranks or {}).get(low, {})
            plens = (stmt.proc_param_lengths or {}).get(low, {})
            pdims = (stmt.proc_param_dims or {}).get(low, {})

            def _iface_decl(dname: str, attrs: Any) -> "Optional[Declaration]":
                """The declaration the interface body wrote for *dname*.

                F2018 15.4.3.2: the interface body IS the procedure's
                declaration, and it states the RESULT variable exactly as it
                states a dummy (``real :: z(n+1)``).  Both are read here so
                the reconstructed specification part is the interface's own,
                not a subset of it.
                """
                ttext = ptypes.get(dname, "")
                if not ttext:
                    return None
                upper_t = ttext.upper()
                # ``CLASS(t)`` and ``TYPE(t)`` declare the same entity; the
                # parser's own declaration path normalizes CLASS to TYPE and
                # records the polymorphism separately (the flag decides the
                # dummy's ABI, the name only the type).
                is_poly = upper_t.startswith("CLASS(")
                if is_poly:
                    upper_t = "TYPE(" + upper_t[len("CLASS("):]
                _shape = pdims.get(dname)
                if isinstance(_shape, list):
                    dim = list(_shape)
                elif _shape is not None:
                    dim = [_shape]
                else:
                    dim = [None] * int(pranks.get(dname, 0) or 0)
                var = VariableInfo(name=dname, dimension=dim)
                # The LEN type parameter travels with the declaration: an
                # assumed/deferred length is the marker the declaration layer
                # reads (-1 / -2), a fixed width is that width.
                clen = int(plens.get(dname, 0) or 0)
                if upper_t.startswith("PROCEDURE(") and upper_t.endswith(")"):
                    # A PROCEDURE DUMMY: the interface body declared it by
                    # writing ``interface / function f ... / end interface``
                    # inside its own body (F2018 15.4.3.2), and the type text
                    # this reconstruction carries says so.  It is spelled the
                    # way the declaration syntax spells it —
                    # ``PROCEDURE(iface), attrs :: name`` — because that is
                    # the form every reader of a PROCEDURE declaration
                    # recognises (``type_decl_pass._procedure_interface_of``
                    # reads the attribute, not the type field).  Emitting the
                    # bare text as a `var_type` left the dummy a plain
                    # variable of an unknown type: the actual bound to it was
                    # passed as an object address instead of a code address
                    # (gap_dg_pure_formal_proc_4's ``&g_``).
                    return Declaration(
                        var_type="PROCEDURE",
                        attributes=[upper_t] + list(attrs or ()),
                        variables=[var],
                    )
                return Declaration(
                    var_type=upper_t,
                    length=clen,
                    length_deferred=(clen == -2),
                    is_polymorphic=is_poly,
                    attributes=list(attrs or ()),
                    variables=[var],
                    fortran_type=FortranType.from_decl(upper_t, 0, clen, dim),
                )

            for dname, attrs in order:
                _d = _iface_decl(dname, attrs)
                if _d is not None:
                    dummy_decls.append(_d)
            # The RESULT variable's declaration is part of the same interface
            # body.  Without it the separate module procedure's result fell to
            # implicit typing — an array result (``real :: z(n+1)``) became a
            # scalar (gap_dg_pr96087).
            if is_func and result_name:
                _r = _iface_decl(result_name, ())
                if _r is not None:
                    dummy_decls.append(_r)
            break

        # ``MODULE PROCEDURE name(d1, d2)`` may also state the list inline.
        inline: List[Dict[str, Any]] = []
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
            self.advance()  # '('
            while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                tok = self.peek()
                if tok.kind == TokenKind.DELIMITER and tok.value == ")":
                    self.advance()
                    break
                if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    inline.append({"type": "variable",
                                   "name": str(self.advance().value).lower()})
                    continue
                self.advance()
        if inline:
            params = inline

        if is_func:
            unit: _PrefixFlags = Function(name=name, params=params,
                                          return_type=ret_type,
                                          result_name=result_name,
                                          source_file=self.source_file,
                                          line=line)
        else:
            unit = Subroutine(name=name, params=params,
                              source_file=self.source_file, line=line)
        # WHICH scope declared this procedure's interface is a fact of the
        # emitted symbol: gfortran mangles a module procedure with the
        # module/submodule whose interface block declared it (measured with
        # ``nm``: an interface in module ``a`` and the body in
        # ``submodule(a) a_b`` gives ``__a_MOD_b``, while an interface
        # declared in the submodule itself gives ``__a.a_b_MOD_b``).  The
        # containing unit is that scope by default, so only a declaration
        # found in an ANCESTOR is recorded.
        if decl_owner is not None and decl_owner is not host:
            unit.module_scope = (getattr(decl_owner, 'name', '') or '').lower()
        self.skip_eol()
        unit.body.extend(dummy_decls)
        self._parse_until_end_procedure(unit.body)
        self._parse_contains_section(unit)
        self._extract_entries(unit)
        return unit

    def _module_procedure_interfaces(
            self, host: ASTNode, proc: str
    ) -> Iterator[Tuple[ASTNode, InterfaceBlock]]:
        """Yield ``(owning unit, INTERFACE block)`` for *proc*'s declaration.

        F2018 15.4.3.2 declares a separate module procedure through an
        interface body, and 15.6.2.5 lets that body live in ANY ANCESTOR scope
        of the unit implementing it.  The scopes are walked nearest first —
        the host itself, then (for a SUBMODULE) its parent submodule chain and
        finally the ancestor module — because the nearest declaration wins if
        a name were ever declared twice.

        The blocks a unit can offer are the interface blocks of its own
        specification part; a declaration the unit only reaches through USE
        is not one of them (a module procedure's declaring scope is an
        ancestor, F2018 15.6.2.5, never a USEd module).
        """
        for unit in [host] + self._submodule_ancestors(host):
            for stmt in getattr(unit, 'body', []) or []:
                if isinstance(stmt, InterfaceBlock):
                    yield unit, stmt

    def _submodule_ancestors(self, host: ASTNode) -> List[ASTNode]:
        """The units that enclose a SUBMODULE's scope, nearest first.

        A submodule's scope extends its parent scope (F2018 11.2.1): the
        PARENT SUBMODULE named by its header, then that submodule's own
        ancestors, and at the root of the chain the ANCESTOR MODULE.  Only
        units parsed in this file are reachable here — the chain is built from
        the ``_scope_units`` registry of the units already parsed.
        """
        chain: List[ASTNode] = []
        if not isinstance(host, Submodule):
            return chain
        parent = getattr(host, 'parent_submodule', "") or ""
        seen = set()
        while parent and parent not in seen:
            seen.add(parent)
            unit = self._scope_units.get(parent)
            if unit is None:
                break
            chain.append(unit)
            parent = getattr(unit, 'parent_submodule', "") or ""
        ancestor = self._scope_units.get(
            getattr(host, 'ancestor_module', "") or "")
        if ancestor is not None and ancestor not in chain:
            chain.append(ancestor)
        return chain

    def _parse_until_end_procedure(self, body: List[ASTNode]) -> None:
        """Parse statements into *body* until ``END PROCEDURE`` consumes it.

        ``_parse_remaining_into_body`` deliberately treats ``END PROCEDURE``
        as a CONSTRUCT end (a sibling construct can close that way), so it
        cannot terminate a separate module procedure body — it would run on
        into whatever follows.  The loop here is the same statement loop with
        the one end it is looking for made explicit.
        """
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                return
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "END":
                nxt = self.tokens[self.pos + 1] \
                    if self.pos + 1 < len(self.tokens) else None
                if nxt is not None and nxt.kind == TokenKind.KEYWORD \
                        and nxt.value.upper() == "PROCEDURE":
                    self.advance()  # END
                    self.advance()  # PROCEDURE
                    if self.peek().kind == TokenKind.IDENTIFIER:
                        self.advance()  # optional name
                    self.skip_to_eol()
                    return
                if nxt is not None and not (
                        nxt.kind == TokenKind.KEYWORD
                        and nxt.value.upper() in _BLOCK_END_KEYWORDS):
                    # END SUBROUTINE / END FUNCTION closes the body too — a
                    # source that spells the enclosing form's end here still
                    # terminates this unit.
                    self.advance()
                    if self.peek().kind == TokenKind.KEYWORD:
                        self.advance()
                    if self.peek().kind == TokenKind.IDENTIFIER:
                        self.advance()
                    self.skip_to_eol()
                    return
            if self._parse_unit_end(body):
                return
            if self._is_unit_boundary():
                return
            if self._parse_type_block_if_decl(body):
                continue
            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)
            construct_name = self._try_parse_construct_name()
            stmt = self.parse_statement()
            if stmt is not None:
                self._attach_label_and_name(stmt, label, construct_name, body)
                if isinstance(stmt, (list, tuple)):
                    body.extend(stmt)
                else:
                    body.append(stmt)
            else:
                self.skip_to_eol()

    def _append_contained(self, contains: List[ASTNode], unit: _PrefixFlags,
                          is_elemental: bool, is_pure: bool) -> None:
        """Append a contained subprogram with its prefix flags.

        ``unit`` is always a parsed SUBROUTINE/FUNCTION (the only units with
        ELEMENTAL/PURE prefixes).
        """
        unit.is_elemental = is_elemental
        unit.is_pure = unit.is_pure or is_pure
        contains.append(unit)
        self.skip_eol()

    def _parse_module_type(self, body: List[ASTNode]) -> bool:
        """Parse a ``TYPE :: name ... END TYPE`` block; True when consumed."""
        if self._at_derived_type_def():
            body.append(self.parse_type_block())
            return True
        return False

    def _parse_module_visibility(self, mod: Union[Module, Submodule]) -> bool:
        """Parse a PRIVATE/PUBLIC visibility statement; True when consumed.

        Handles ``private`` (default), ``private :: a, b``, and the same for
        public.
        """
        if self.peek().kind != TokenKind.KEYWORD or \
           self.peek().value.upper() not in ("PRIVATE", "PUBLIC"):
            return False
        vis_kw = self.advance().value.upper()
        vis_names = []
        # optional `::`
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
        while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            vis_names.append(self.advance().value.lower())
            if not self.match(TokenKind.DELIMITER, ","):
                break
            self.advance()
        self.skip_to_eol()
        if vis_names:
            if vis_kw == "PRIVATE":
                mod.private_names.extend(vis_names)
            else:
                mod.public_names.extend(vis_names)
        else:
            # bare `private` / `public` (no list) sets the default
            if vis_kw == "PRIVATE":
                mod.private_default = True
            else:
                mod.private_default = False
        return True

    def parse_module(self) -> Module:
        line = self._unit_line()
        self.advance()  # MODULE
        name = ""
        # Fortran has no reserved words: a module may be named after a
        # keyword (``module type``, gap_dg_elemental_subroutine_2).  Reading
        # only an IDENTIFIER left the name empty, so every ``use type`` and
        # every reference into the module resolved to nothing and the unit's
        # expressions stayed untyped.  This is the same rule
        # ``parse_type_block`` already applies to a keyword-named type.
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value
        self.skip_eol()

        mod = Module(name=name, source_file=self.source_file, line=line)
        self._register_scope_unit(mod)
        self._parse_module_scope_body(mod)
        return mod

    def parse_submodule(self) -> Submodule:
        """Parse ``SUBMODULE (parent-identifier) submodule-name`` (F2018 R1416).

        The HEADER is the whole point of this method.  Routing a SUBMODULE to
        ``parse_module`` (which consumes what it thinks is a MODULE keyword and
        then reads a NAME) read the ``(`` as the name, so the submodule
        reached codegen as an UNNAMED module: its ``module procedure`` body was
        emitted in the "unnamed" scope and the parent — the scope that
        declares the procedure and owns its interface — was lost entirely
        (``F2C_ABI_MODULE(unnamed, b)`` for a reference symbol gfortran spells
        ``__a_MOD_b``).

        ``parent-identifier`` (R1418) is ``ancestor-module-name
        [: parent-submodule-name]``.  Both halves are recorded: the ancestor
        module is the root of the scope chain whose interface blocks may
        declare a ``module procedure`` written here, and the parent submodule
        is the next link of that chain.  Fortran has no reserved words, so
        either name may be lexed as a KEYWORD (6.3.2).
        """
        line = self._unit_line()
        self.advance()  # SUBMODULE
        ancestor = ""
        parent_sub = ""
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()  # (
            ancestor = self._read_scope_name()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()  # :
                parent_sub = self._read_scope_name()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()  # )
        name = self._read_scope_name()
        self.skip_to_stmt_end()
        sub = Submodule(name=name.lower(), ancestor_module=ancestor.lower(),
                        parent_submodule=parent_sub.lower(),
                        source_file=self.source_file, line=line)
        self._register_scope_unit(sub)
        self._parse_module_scope_body(sub)
        return sub

    def _register_scope_unit(self, unit: ASTNode) -> None:
        """Record a MODULE/SUBMODULE so a later SUBMODULE can find its ancestors.

        The registry is the answer to "where is the unit whose NAME this
        header wrote" — the chain itself is then read from those units' own
        headers, so nothing here duplicates the scope relation.
        """
        low = (getattr(unit, 'name', '') or '').lower()
        if low:
            self._scope_units[low] = unit

    def _read_scope_name(self) -> str:
        """Read one module/submodule NAME of a ``SUBMODULE`` header.

        Fortran ignores blanks inside a name, so consecutive name tokens are
        joined (``my mod`` is ``mymod``).  Reading stops at the first token
        that cannot be part of a name — the ``:`` separator or the ``)`` that
        closes ``parent-identifier`` — or at the end of the statement, which
        is what ends the ``submodule-name`` that follows the group.
        """
        parts: List[str] = []
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                            TokenKind.INTEGER_LIT):
                parts.append(str(self.advance().value))
                continue
            break
        return "".join(parts)

    def _parse_module_scope_body(self, unit: Union[Module, Submodule]) -> None:
        """Parse the specification part and CONTAINS of a MODULE-like unit.

        One loop for MODULE and SUBMODULE: both spell a specification part of
        declarations and interface blocks followed by an optional CONTAINS
        section, and both end at their own END statement (``_parse_module_end``
        treats ``END SUBMODULE`` the same way as ``END MODULE``).
        """
        body = unit.body
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            if self._parse_module_end():
                break
            if self.match(TokenKind.KEYWORD, "CONTAINS"):
                self._parse_module_contains(unit)
                continue
            if self._parse_module_type(body):
                continue
            # Check for LABEL (fixed-format LABEL or free-format INTEGER_LIT)
            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)
            if self._parse_module_visibility(unit):
                continue
            stmt = self.parse_statement()
            if stmt is not None:
                if label:
                    stmt.label = label
                body.append(stmt)
            else:
                self.skip_to_eol()


    def parse_type_block(self) -> ASTNode:
        """Parse TYPE [, attr-spec-list] :: name ... END TYPE block."""
        self.advance()  # consume TYPE
        parent_name, access_spec = self._skip_type_attr_list()
        self._skip_type_colons()
        name = ""
        # Fortran has no reserved words: a derived type may be named after a
        # keyword (``type data ... end type``), which the lexer classifies as
        # KEYWORD.  Reading only IDENTIFIER left the block's name empty, so
        # ``type(data) :: y`` could not be matched to its own definition and
        # every ``y%c`` stayed untyped (H008).
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value
        if name:
            # This name denotes a derived type from here on, which is what
            # makes a later ``TYPE name`` statement a DECLARATION rather than
            # an output statement (see ``_at_type_output_stmt``).
            self._declared_type_names.add(name.lower())
        # The header ends at the STATEMENT end, not at the newline: a
        # one-line ``type t; integer :: x; end type`` is legal (F2018 6.3.2)
        # and skipping to EOL dropped the members AND the END TYPE, so the
        # block ran on into the next statement of the module
        # (gap_dg_generic_15's INTERFACE block).
        self.skip_to_stmt_end()

        tdecl = TypeDeclaration(name=name, source_file=self.source_file,
                                extends=parent_name, access=access_spec)

        # Parse members/bindings until END TYPE.  The type's CONTAINS section
        # is tracked here rather than inside _parse_type_block_line: it is a
        # property of where the line sits in the block, and it is what
        # distinguishes the two meanings of the PROCEDURE keyword — before
        # CONTAINS it introduces a proc-COMPONENT (R741), inside it a
        # type-BOUND procedure (R446).
        in_contains = False
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            if (not in_contains
                    and self.peek().kind == TokenKind.KEYWORD
                    and self.peek().value.upper() == "CONTAINS"):
                self.advance()
                self.skip_to_eol()
                in_contains = True
                continue
            if not self._parse_type_block_line(tdecl, in_contains):
                break
        return tdecl

    def _skip_type_attr_list(self) -> Tuple[str, str]:
        """Read a derived-type statement's optional ``, type-attr-spec-list``.

        F2018 R728: ``ABSTRACT | access-spec | BIND(C) | EXTENDS(parent)``.
        The list runs from the comma up to the ``::`` that follows it; a
        parenthesized spec (``EXTENDS(parent)``) holds no ``:`` of its own,
        so stopping at the first ``:`` delimiter is exact.

        Returns ``(extends parent name, access spec)``, both lower case and
        empty when absent.  TWO facts in the list change what a consumer may
        conclude, so neither is skipped:

        * the EXTENDS parent — a child object holds its parent as a component
          (F2018 7.5.1), so every component of the parent is reachable
          through the child;
        * the ACCESS SPEC — ``type, public :: t`` is the type's access
          attribute (F2018 8.4.1.2), and it is the ONLY statement of that
          attribute for a type whose module writes a bare ``private``.  It is
          not in the module's ``public ::`` list, so a reader that consulted
          only that list treated a public type as private and dropped
          everything derived from it — including the generic INTERFACE that
          carries the type's own name (measured: gap_dg_constructor_6, whose
          ``interface temp_node_t`` never resolved and the reference fell back
          to a structure constructor).
        """
        parent = ""
        access = ""
        if not (self.peek().kind == TokenKind.DELIMITER
                and self.peek().value == ","):
            return parent, access
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.peek().kind == TokenKind.DELIMITER \
                    and self.peek().value == ":":
                break
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) \
                    and str(self.peek().value).upper() in ("PUBLIC", "PRIVATE"):
                access = str(self.advance().value).lower()
                continue
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) \
                    and str(self.peek().value).upper() == "EXTENDS":
                self.advance()
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    if self.peek().kind in (TokenKind.IDENTIFIER,
                                            TokenKind.KEYWORD):
                        parent = self.peek().value.lower()
                        self.advance()
                    while self.peek().kind not in (TokenKind.EOF,
                                                   TokenKind.EOL) \
                            and not self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                continue
            self.advance()
        return parent, access

    def _skip_type_colons(self) -> None:
        """Skip the ``::`` separator after TYPE."""
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()

    def _parse_type_block_line(self, tdecl: TypeDeclaration,
                               in_contains: bool = False) -> bool:
        """Parse one TYPE-block line; False when END TYPE was consumed.

        *in_contains* is True once the block's CONTAINS keyword has been
        consumed: from there on the PROCEDURE keyword introduces a type-bound
        procedure binding (R446) rather than a proc-component (R741).
        """
        if self.match(TokenKind.KEYWORD, "END"):
            self.advance()
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "TYPE":
                self.advance()
            if self.peek().kind == TokenKind.IDENTIFIER:
                self.advance()  # optional type name
            self.skip_to_eol()
            return False
        # The single-token spelling ``ENDTYPE`` (F2018 6.3.2 allows every
        # END statement to be written without a space).  It is not in the
        # lexer's keyword table — Fortran keywords are not reserved, so it
        # arrives as an IDENTIFIER and must be matched on TEXT, exactly like
        # GENERIC/FINAL below.  Unrecognised, it fell into the member branch
        # and the block never ended: every following declaration became a
        # member of the type (gap_dg_alloc_comp_auto_array_1's ``list_size``
        # and two ``vocab_swap`` locals).
        if str(self.peek().value or "").upper() == "ENDTYPE":
            self.advance()
            if self.peek().kind == TokenKind.IDENTIFIER:
                self.advance()  # optional type name
            self.skip_to_eol()
            return False
        if self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() == "SEQUENCE":
            self.advance()
            tdecl.is_sequence = True
            self.skip_to_eol()
            return True
        if self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() in ("PRIVATE", "PUBLIC"):
            self.advance()
            self.skip_to_eol()
            return True
        if self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() == "CONTAINS":
            # A second CONTAINS (already in the section): not legal Fortran,
            # but skipping the rest of the block is the safe reading of a
            # malformed one.
            while self.peek().kind != TokenKind.EOF:
                if self.match(TokenKind.KEYWORD, "END"):
                    break
                self.skip_to_eol()
                self.skip_eol()
            return False
        _kw = str(self.peek().value or "").upper() \
            if self.peek().kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) \
            else ""
        if in_contains and _kw in ("PROCEDURE", "GENERIC", "FINAL"):
            # Matched on the TEXT, not on TokenKind.KEYWORD: GENERIC and FINAL
            # are not in the lexer's keyword set, so they arrive as
            # identifiers — a keyword-only test dropped a `generic ::` binding
            # without a trace.  Inside a type's CONTAINS section these three
            # words are the binding-statement keywords and nothing else.
            self._parse_type_bound_procedure(tdecl)
            return True
        if self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() == "PROCEDURE":
            # proc-component-def-stmt (F2018 R741): the TYPE block's
            # ``PROCEDURE(iface), POINTER, NOPASS :: c => null()``.  It must
            # be tested before the plain member branch below, whose keyword
            # set does not contain PROCEDURE — the line used to fall through
            # to ``skip_to_eol()``, so the component did not exist at all.
            _append_type_members(tdecl,
                                 self.parse_procedure_component_decl(),
                                 is_pointer=True,
                                 native_expression_slots=self._native_expression_slots)
            return True
        # Parse member declaration (INTEGER, REAL, ...).
        tok = self.peek()
        if tok.kind == TokenKind.KEYWORD and tok.value.upper() in (
                "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX",
                "LOGICAL", "CHARACTER", "BYTE", "DOUBLECOMPLEX", "TYPE",
                "CLASS"):
            mem_decl = self.parse_declaration()
            if mem_decl is not None:
                is_pointer = "POINTER" in getattr(mem_decl, "attributes", [])
                _append_type_members(
                    tdecl, mem_decl, is_pointer,
                    native_expression_slots=self._native_expression_slots,
                    native_type_selector_slots=self._native_type_selector_slots)
        else:
            self.skip_to_eol()
        return True

    def _parse_type_bound_procedure(self, tdecl: TypeDeclaration) -> None:
        """Parse one binding statement of a TYPE block's CONTAINS section.

        F2018 R446 ``procedure [(interface-name)] [, binding-attr-list] ::
        binding-name [=> procedure-name]``, R450 ``generic :: generic-name
        => binding-name-list`` and R454 ``final :: final-subroutine-name-list``.

        A binding's declaration lives in the type that owns it (that is the
        Fortran rule: the binding is a component of the derived type), so it
        is recorded on ``tdecl.bindings`` — the same place the type's members
        are recorded — rather than in any name-keyed side table.  A FINAL
        binding names a procedure but declares no callable ``%name``, so its
        names go in ``tdecl.finals`` (R454's own list), which is what the
        finalization call sites are derived from (F2018 7.5.3.2 / 9.7.3.2).
        """
        from src.ast_nodes import TypeBoundProcedure
        kw = self.peek().value.upper()
        if kw == "FINAL":
            # ``final :: s1, s2`` — the ``::`` is required by R454, and the
            # list is comma-separated procedure names.  A name may be spelled
            # like a keyword (Fortran has no reserved words), so both token
            # kinds are accepted, the same reading GENERIC uses.
            self.advance()  # FINAL
            self._skip_type_colons_for_bindings()
            while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                tok = self.peek()
                if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    name = str(self.advance().value).lower()
                    if name not in tdecl.finals:
                        tdecl.finals.append(name)
                    continue
                self.advance()  # ',' separator
            return
        if kw == "GENERIC":
            self.advance()
            self._skip_type_colons_for_bindings()
            name = ""
            specifics: list = []
            while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                tok = self.peek()
                # A generic-spec written with a PARENTHESISED operator —
                # ``generic :: assignment(=) => s`` / ``operator(+) => s``
                # (F2018 R450/R453).  The binding's NAME is the spec, not the
                # keyword that opens it, and it is the SAME name the
                # module-level declaration records (``INTERFACE ASSIGNMENT(=)``
                # → ``_parse_interface_header``) and the layer that resolves a
                # reference looks up — a reference writes ``str = f``, and the
                # name ``assignment(=)`` is what that resolves under.  Recording
                # only the keyword left the type-bound generic unresolvable
                # (the assignment stayed a raw ``str = f``).
                nxt = self.tokens[self.pos + 1] \
                    if self.pos + 1 < len(self.tokens) else None
                if (tok.kind == TokenKind.KEYWORD
                        and str(tok.value).upper() in ("OPERATOR", "ASSIGNMENT")
                        and nxt is not None
                        and nxt.kind == TokenKind.DELIMITER
                        and nxt.value == "("):
                    kind = str(self.advance().value).upper()  # OPERATOR/ASSIGNMENT
                    self.advance()                            # '('
                    spec = str(self.advance().value)          # '+', '=', '.in.'
                    self.match(TokenKind.DELIMITER, ")")
                    if kind == "ASSIGNMENT":
                        name = f"assignment({spec.lower()})"
                    elif self._is_operator_spec_spelling(spec):
                        from src.lexer.lexer import operator_name
                        name = operator_name(spec)
                    else:
                        name = f"operator({spec.lower()})"
                    continue
                if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    text = str(self.advance().value).lower()
                    if not name:
                        name = text
                        # A DEFINED-I/O generic-spec (F2018 R501:
                        # ``READ (FORMATTED)`` / ``WRITE (UNFORMATTED)``).
                        # The parenthesised mode is part of the generic-spec
                        # itself, not a specific binding: recording it as a
                        # specific made ``generic :: write(formatted) => s``
                        # indistinguishable from a generic with a specific
                        # named ``formatted``, and the defined-I/O lookup
                        # then had no way to name the binding it wants.  It
                        # is recorded under its full spelling, exactly as
                        # ``assignment(=)`` records its own spec above.
                        if (text in ("read", "write")
                                and self.peek().kind == TokenKind.DELIMITER
                                and self.peek().value == "("):
                            self.advance()  # '('
                            if self.peek().kind in (TokenKind.IDENTIFIER,
                                                    TokenKind.KEYWORD):
                                name = (f"{text}("
                                        f"{str(self.advance().value).lower()})")
                            self.match(TokenKind.DELIMITER, ")")
                    else:
                        specifics.append(text)
                    continue
                if tok.kind == TokenKind.OPERATOR \
                        and self._is_operator_spec_spelling(str(tok.value)):
                    # ``generic :: operator(.in.) => s`` (R450).  The binding
                    # name is the operator's own spelling inside the parens —
                    # the same name a module-level ``INTERFACE OPERATOR(.in.)``
                    # carries — and a reference writes the operator, never the
                    # specific, so a generic recorded under any OTHER name here
                    # could never be looked up: the defined operator stayed
                    # unresolved and the H008 gate rejected the unit
                    # (gap_defined_operator_dotted_type_bound).  A spelling
                    # that is not a defined-operator name is left to the
                    # separator path below, so ``generic :: operator(-) =>``
                    # still parses as before.
                    from src.lexer.lexer import operator_name
                    name = operator_name(str(tok.value))
                    self.advance()
                    continue
                self.advance()  # '=>' / ',' separators
            if name:
                tdecl.bindings.append(TypeBoundProcedure(
                    name=name.lower(), target="", generics=specifics))
            return
        # PROCEDURE [(interface-name)] [, binding-attr-list] :: name [=> target]
        self.advance()  # PROCEDURE
        iface_name = ""
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
            depth = 0
            while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                t = self.advance()
                if t.kind == TokenKind.DELIMITER and t.value == "(":
                    depth += 1
                    # The FIRST word inside the group is the interface-name
                    # (R446: ``procedure (interface-name)``).  A DEFERRED
                    # binding has no ``=> target``, so this name is the only
                    # thing that identifies the procedure, and the interface
                    # statement is the only declaration of its result type and
                    # dummies (F2018 15.4.3.2).  Discarding it left
                    # ``this%square(x)`` with nothing to resolve against.
                    if depth == 1 and not iface_name and self.peek().kind in (
                            TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        iface_name = str(self.peek().value).lower()
                elif t.kind == TokenKind.DELIMITER and t.value == ")":
                    depth -= 1
                    if depth == 0:
                        break
        nopass = False
        # ``DEFERRED`` (R446): the binding binds no procedure of this code;
        # its ``procedure(iface)`` declaration names an interface instead.
        # Recorded because that is what tells a DEFINED-I/O lookup whether
        # the specific it found has a procedure to call at all.
        deferred = False
        # ``PASS [(arg-name)]`` (R447 pass-arg-spec): the name is the DUMMY of
        # the target that receives the passed object.  It is the binding
        # declaration's own answer to "which dummy is the passed object" —
        # the omitted spec means the target's FIRST dummy, and it is NOT
        # always the first — so it is recorded and travels with the binding
        # (``TypeBoundProcedure.pass_arg``).  Every layer that drops, offsets
        # or inserts that slot reads it (``hir.call_args``), which is why
        # discarding it here shifted every actual of such a reference by one.
        pass_arg = ""
        # ``NON_OVERRIDABLE`` (R446): the binding cannot be overridden, so a
        # reference through it never needs the run-time lookup F2018 15.5.2.4
        # otherwise requires.  Recorded because it is the ONLY attribute that
        # suppresses that lookup; dropping it made every ``class(t)`` binding
        # call static.
        non_overridable = False
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == ":":
                break
            # The binding-attr list (R446) is comma-separated and the ``::``
            # separator is OPTIONAL: ``procedure get_junk`` is a complete
            # binding statement.  The scan for attributes therefore stops at
            # the first word that is not one of them — otherwise it consumed
            # the binding NAME as a stray attribute and the binding vanished
            # (gap_dg_finalize_41's ``procedure get_junk`` and
            # gap_dg_module_procedure_6's ``procedure set_diameter``).
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) \
                    and str(tok.value).upper() not in _BINDING_ATTR_WORDS:
                break
            if str(tok.value).upper() == "NOPASS":
                nopass = True
            if str(tok.value).upper() == "DEFERRED":
                deferred = True
            if str(tok.value).upper() == "NON_OVERRIDABLE":
                non_overridable = True
            if str(tok.value).upper() == "PASS":
                self.advance()
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == "(":
                    self.advance()  # '('
                    if self.peek().kind in (TokenKind.IDENTIFIER,
                                            TokenKind.KEYWORD):
                        pass_arg = str(self.advance().value).lower()
                    # Consume the rest of the spec up to and including its
                    # closing ')' — a parameterized spec may nest parens, so
                    # the depth is counted from the one already consumed.
                    depth = 1
                    while self.peek().kind not in (TokenKind.EOL,
                                                   TokenKind.EOF):
                        t = self.advance()
                        if t.kind == TokenKind.DELIMITER and t.value == "(":
                            depth += 1
                        elif t.kind == TokenKind.DELIMITER and t.value == ")":
                            depth -= 1
                            if depth == 0:
                                break
                continue
            self.advance()
        # The attribute scan above stopped at the binding-name list, so only
        # the (optional) ``::`` separator is left to skip.  The generic path
        # above needs ``_skip_type_colons_for_bindings`` because there the
        # name IS written after ``::``; here that skipper would eat a name
        # written without one.
        self._skip_type_colons()
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == ",":
                self.advance()
                continue
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                binding_name = str(self.advance().value).lower()
                target = binding_name
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == "(":
                    # ``procedure :: name(arg)`` — a parameterized binding
                    # (Fortran 2018 R446 does not allow it, but a source-level
                    # macro that has not been expanded writes this shape).
                    # Consume the group; it is not a second binding name.
                    depth = 0
                    while self.peek().kind not in (TokenKind.EOL,
                                                   TokenKind.EOF):
                        t = self.advance()
                        if t.kind == TokenKind.DELIMITER and t.value == "(":
                            depth += 1
                        elif t.kind == TokenKind.DELIMITER and t.value == ")":
                            depth -= 1
                            if depth == 0:
                                break
                # ``=> procedure-name`` (the lexer emits '=' then '>').
                if self.match(TokenKind.OPERATOR, "=") \
                        and self.pos + 1 < len(self.tokens) \
                        and self.tokens[self.pos + 1].kind == TokenKind.OPERATOR \
                        and self.tokens[self.pos + 1].value == ">":
                    self.advance()  # =
                    self.advance()  # >
                    if self.peek().kind in (TokenKind.IDENTIFIER,
                                            TokenKind.KEYWORD):
                        target = str(self.advance().value).lower()
                tdecl.bindings.append(TypeBoundProcedure(
                    name=binding_name, target=target, nopass=nopass,
                    pass_arg=pass_arg, iface=iface_name,
                    deferred=deferred, non_overridable=non_overridable))
                continue
            self.advance()  # skip unexpected tokens

    @staticmethod
    def _is_operator_spec_spelling(spelling: str) -> bool:
        """Whether *spelling* is a DEFINED operator's name — ``.name.``.

        Asked of a binding statement's ``OPERATOR`` spec.  An intrinsic
        operator is written as a bare symbol (``OPERATOR(+)``,
        ``OPERATOR(//)``) and keeps its spelling; a letter run between dots is
        the program's own name and is the binding's name.
        """
        from src.lexer.lexer import is_defined_operator
        return is_defined_operator(spelling)

    def _skip_type_colons_for_bindings(self) -> None:
        """Skip the ``::`` separator of a CONTAINS binding statement.

        Unlike ``_skip_type_colons`` this also skips the binding attribute
        list that may precede it (``procedure, public :: name``), since R446
        puts the attributes before the ``::`` and nothing else after it.
        """
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.peek().kind == TokenKind.DELIMITER \
                    and self.peek().value == ":":
                break
            self.advance()
        self._skip_type_colons()

    def _parse_structure_record_member(self,
                                       sdecl: StructureDeclaration) -> None:
        """Parse a nested RECORD member into a STRUCTURE declaration."""
        self.advance()  # consume RECORD
        rec_name = ""
        if self.match(TokenKind.OPERATOR, "/") \
                or self.match(TokenKind.DELIMITER, "/"):
            self.advance()  # consume /
            if self.peek().kind == TokenKind.IDENTIFIER:
                rec_name = self.advance().value
            if self.match(TokenKind.OPERATOR, "/") \
                    or self.match(TokenKind.DELIMITER, "/"):
                self.advance()  # consume /
        for rv in self._parse_identifier_list():
            sdecl.members.append(TypeMember(
                name=rv, var_type=f"TYPE({rec_name})", kind=0, char_len=0,
                dimension=[], initial_value=None, is_pointer=False))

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
                self._parse_structure_record_member(sdecl)
                continue
            # Parse member declaration (INTEGER, REAL, etc.)
            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD and tok.value.upper() in (
                "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE",
                "DOUBLECOMPLEX"
            ):
                mem_decl = self.parse_declaration()
                if mem_decl is not None:
                    _append_type_members(
                        sdecl, mem_decl, False,
                        native_expression_slots=self._native_expression_slots,
                        native_type_selector_slots=self._native_type_selector_slots)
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
                # A dimension bound is either an integer literal or a
                # symbolic name string (the raw parse.json shape).
                dim: List[Any] = []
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

    def parse_interface(self) -> InterfaceBlock:
        """Parse INTERFACE [name] ... END INTERFACE block."""
        self.advance()  # consume INTERFACE
        name = self._parse_interface_header()

        iface = InterfaceBlock(name=name, source_file=self.source_file)

        # Parse body until END INTERFACE
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            # Check for END [INTERFACE]
            if self._skip_interface_end():
                break
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "END":
                # END of a contained subroutine/function — skip and continue
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                continue
            # [MODULE] PROCEDURE [::] name[, name]...
            #
            # F2018 R1511 spells the procedure-stmt of an interface block with
            # MODULE OPTIONAL: ``PROCEDURE check_r4`` is the same statement as
            # ``MODULE PROCEDURE check_r4``.  Only the MODULE spelling was
            # recognized, so a generic block written without it collected NO
            # specifics — the block parsed as an InterfaceBlock with an empty
            # ``procedures`` list, ``interface_map`` therefore never learned
            # the generic ('type_decl_pass' registers a name only when it has
            # specifics), and the call site kept the generic's own name and
            # emitted `check_`, a symbol nothing defines (gcc-15 gfortran.dg /
            # bessel_1.f90, erfc_scaled_1.f90, hypot_1.f90,
            # complex_intrinsic_5.f90).
            # The name after PROCEDURE may be spelled like a KEYWORD
            # (F2018 6.3.2 — no name is reserved), so the guard accepts
            # either class; requiring IDENTIFIER here left the whole
            # branch untaken and the block collected no specific
            # (gap_dg_pr114012's ``procedure assign``).
            _bare_proc = (self.peek().kind == TokenKind.KEYWORD
                          and self.peek().value.upper() == "PROCEDURE"
                          and self.pos + 1 < len(self.tokens)
                          and (self.tokens[self.pos + 1].kind in (
                                   TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                               or self.tokens[self.pos + 1].value == ":"))
            if ((self.match(TokenKind.KEYWORD, "MODULE") and
                 self.pos + 1 < len(self.tokens) and
                 self.tokens[self.pos + 1].kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and
                 self.tokens[self.pos + 1].value.upper() == "PROCEDURE")
                    or _bare_proc):
                if not _bare_proc:
                    self.advance()  # MODULE
                self.advance()  # PROCEDURE
                # R1509 makes the `::` separator OPTIONAL.  It is lexed as
                # two ':' delimiter tokens, and without skipping it the name
                # list below started on a ':' and collected NOTHING — so every
                # specific written `module procedure :: name` was dropped from
                # the interface and the generic reached the emitter as a bare
                # name (the corpus spelling; the round-26 audit's
                # `module procedure add_i, add_r` case had no `::`).
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                # F2018 C.10.3: the list is comma-separated and may name any
                # number of specifics.  Keeping only the first dropped every
                # later one from the generic-resolution candidate set, so a
                # call that matched a later specific emitted an undeclared
                # name (round-26 audit, O1: `module procedure add_i, add_r`
                # left `add(1.5,2.5)` as a bare `add(...)`).
                # A PROCEDURE-STMT's name is a plain NAME, and Fortran
                # reserves none (F2018 6.3.2) — so it may be lexed as a
                # KEYWORD.  Reading only IDENTIFIER collected nothing, and
                # the block then registered no specific: ``module procedure
                # assign`` left ``a = f()`` an intrinsic assignment
                # (gap_dg_finalize_48), and gap_dg_pr114012's
                # ``interface assignment(=) ; procedure assign`` never
                # registered ``assignment(=)`` at all, so every ``i = 1``
                # stayed an intrinsic assignment the struct cannot take.
                while self.peek().kind in (TokenKind.IDENTIFIER,
                                           TokenKind.KEYWORD):
                    _sp = self.advance().value
                    iface.procedures.append(_sp)
                    iface.module_procedures.append(_sp)
                    if self.peek().kind == TokenKind.DELIMITER \
                            and self.peek().value == ',':
                        self.advance()  # ,
                        continue
                    break
                self.skip_to_eol()
            # Abstract interface procedure (``INTERFACE FUNCTION F(...) ...
            # END FUNCTION`` / ``INTERFACE SUBROUTINE S(...) ... END
            # SUBROUTINE``): record the procedure name so the call site
            # resolves (MYSTRAN UTIL/UNIX_TIME.f03 declares
            # ``INTERFACE FUNCTION C_TIME(TLOC) BIND(C,...)``), then skip the
            # signature/body lines up to the matching END.
            # The head may also carry a TYPE PREFIX — ``LOGICAL FUNCTION
            # SELECT_PROC_TYPE(WR, WI)`` in every LAPACK ?gees/?gges family
            # routine.  That prefix is not decoration: it is the only place
            # the procedure's result type is written down, and
            # ``PROCEDURE(SELECT_PROC_TYPE) :: SELECT`` inherits it.  Dropping
            # it left the interface EMPTY (see ``proc_return_types`` below)
            # and every such dummy fell back to implicit REAL.
            # A MODULE SUBPROGRAM interface body (F2018 R1506/R1545):
            # ``interface / module subroutine s(...) / ... / end subroutine``.
            # The MODULE keyword is part of the interface body's prefix, and
            # skipping the line dropped the body entirely — the separate
            # module procedure that implements it then had no declaration at
            # all (gap_dg_module_procedure_6).
            #
            # The prefixes and MODULE come in EITHER order: R1527 lets a
            # procedure-stmt prefix precede the MODULE keyword, and the corpus
            # writes ``pure module subroutine b(x, f)``.  Consuming MODULE
            # once BEFORE the prefix loop therefore missed exactly that
            # spelling — the block kept only the NESTED interface's ``f``, the
            # generic ``new`` registered no dummies at all, its procedure
            # dummy ``f`` was never classified (so a CONTAINS function actual
            # was passed as a linker symbol), and the whole interface body of
            # ``b`` disappeared (measured: gap_dg_pure_formal_proc_4).  One
            # loop consumes both kinds until the head is reached.
            while True:
                if self.peek().kind == TokenKind.KEYWORD \
                        and self.peek().value.upper() == "MODULE" \
                        and self.pos + 1 < len(self.tokens) \
                        and self.tokens[self.pos + 1].kind == TokenKind.KEYWORD \
                        and self.tokens[self.pos + 1].value.upper() in (
                            "FUNCTION", "SUBROUTINE"):
                    self.advance()  # MODULE
                    continue
                if self.peek().kind == TokenKind.KEYWORD \
                        and self.peek().value.upper() in _FUNC_PREFIX_WORDS:
                    self._skip_func_prefixes()
                    continue
                break
            # The other prefixes (F2018 R1527): ELEMENTAL / PURE / IMPURE /
            # RECURSIVE may precede the head inside an interface body too.
            # They carry no type information, so they are consumed and
            # dropped — but leaving them unconsumed meant the head was not
            # recognized, the body was skipped line by line, and the
            # interface came out EMPTY (gap_dg_elemental_function_5's
            # ``elemental function elem_func``).
            self._skip_func_prefixes()
            if self.peek().kind == TokenKind.KEYWORD \
                    and (self.peek().value.upper() in ("FUNCTION", "SUBROUTINE")
                         or self.peek().value.upper() in _TYPE_KEYWORDS):
                ret_type, proc_name = self._parse_interface_proc_head(iface)
                if proc_name is None:
                    continue
                if ret_type is not None:
                    iface.proc_return_types[proc_name.lower()] = ret_type
                if self._iface_result:
                    iface.proc_result_names[proc_name.lower()] = \
                        self._iface_result
                # The RESULT variable's NAME (``RESULT(d)`` or the function's
                # own name) — captured at the head by
                # ``_parse_interface_bind_c_name`` — identifies which body
                # declaration is the result rather than an argument.
                self._skip_to_interface_proc_end(
                    iface, proc_name,
                    self._iface_result or proc_name.lower())
            else:
                self.skip_to_eol()
        return iface

    def _parse_interface_proc_head(self, iface: "InterfaceBlock"
                                   ) -> Tuple[Optional[str], Optional[str]]:
        """Consume an interface procedure head.

        Handles both the bare form (``FUNCTION F(...)`` / ``SUBROUTINE
        S(...)``) and the type-prefixed form (``LOGICAL FUNCTION F(...)``),
        recording the procedure name on *iface*.  Returns ``(result_type,
        proc_name)``: the Fortran result type of a type-prefixed FUNCTION,
        else None — a SUBROUTINE has no result type, and a bare FUNCTION
        writes its type on a declaration line inside the body instead.
        ``proc_name`` is None when no name could be parsed.
        """
        selector_slot_start = len(getattr(self, "_native_type_selector_slots", ()))
        ret_type: Optional[str] = None
        # F2018 R1527 makes the procedure-prefix a set: PURE / ELEMENTAL /
        # RECURSIVE / IMPURE may precede the type-spec as well as follow it.
        # Consume a leading prefix first so a later name such as DOUBLE is not
        # mistaken for the start of a type declaration.
        self._skip_func_prefixes()
        if self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() in _TYPE_KEYWORDS:
            ret_type = self._parse_interface_type_prefix()
            # F2018 R1527: the FUNCTION statement's prefix is a SET — the
            # type-spec and the PURE / ELEMENTAL / RECURSIVE / IMPURE
            # keywords may be written in ANY order, so a prefix after the
            # type is the same declaration (``integer pure function fn(x)``).
            # Returning here left the head unrecognized, the body skipped
            # line by line, and the interface EMPTY — so ``fn`` lost its
            # result type (measured: gap_dg_char_result_7's
            # ``character(len = fn(i))``, whose length came out REAL).
            self._skip_func_prefixes()
        if self.peek().kind != TokenKind.KEYWORD:
            return None, None
        kw = self.peek().value.upper()
        if kw not in ("FUNCTION", "SUBROUTINE"):
            return None, None
        self.advance()  # FUNCTION / SUBROUTINE
        if self.peek().kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return None, None
        branch = self._normalized_branch_cursor()
        site_read = branch.peek() if branch is not None else self._production_cursor.peek()
        proc_name = self.advance().value
        site_anchor = None
        if isinstance(site_read, ReadToken):
            from src.parser.production_values import SyntaxNameSyntax, SyntaxTokenValue
            site_anchor = SyntaxNameSyntax(SyntaxTokenValue.from_read_token(site_read))
        selector_slots = getattr(self, "_native_type_selector_slots", None)
        if selector_slots is not None:
            for index in range(selector_slot_start, len(selector_slots)):
                selector_slots[index] = replace(
                    selector_slots[index], owner=iface,
                    field_key="proc_return_kind_selector",
                    site_anchor=site_anchor)
        iface.procedures.append(proc_name)
        # The DUMMY-ARGUMENT list, in the order the head writes it — the
        # position order every later reader indexes by.  Recorded here (not
        # by the body scan, which sees the declarations in written order and
        # may omit or reorder them) so ``proc_params`` keeps the interface's
        # own dummy order.
        iface.proc_params[proc_name.lower()] = [
            (n, ()) for n in self._parse_interface_dummy_names()]
        # BIND(C, NAME='sym') — the C linker symbol (UNIX_TIME.f03
        # declares ``FUNCTION C_TIME(TLOC) BIND(C, NAME='time')``).  A
        # ``RESULT(name)`` between the parameter list and BIND(C) is captured
        # here too (``self._iface_result``).
        self._iface_result = ""
        bind_name = self._parse_interface_bind_c_name(proc_name)
        if bind_name:
            iface.bind_c_names[proc_name.lower()] = bind_name
        if kw == "SUBROUTINE":
            return None, proc_name
        return ret_type, proc_name

    def _parse_interface_type_prefix(self) -> Optional[str]:
        """Consume a type-spec at the head of an interface procedure.

        Returns the Fortran type keyword (``LOGICAL``, ``DOUBLE PRECISION``,
        ...) for the caller to hand to ``FortranType.from_decl``, or None
        when no type keyword is present.  ``DOUBLE PRECISION`` is spelled
        with a blank in the source, so it is joined here.  A token that is
        not a plain type keyword stops the scan immediately without being
        consumed.

        The KIND selector is RECORDED, not merely consumed: it is part of the
        declaration (F2018 7.4.4.2), and a call THROUGH an interface dummy
        reads the result type from here.  Dropping it made every
        ``real(kind=8) function`` inside an INTERFACE block a default-width
        REAL, so the call site cast the dummy to ``f2c_r4(*)(void*)`` and read
        a 4-byte value out of an 8-byte result — measured: gap_dg_interface_19,
        whose ``write(temp,'(f16.10)') a(4.0d0)`` printed garbage and tripped
        its own comparison.  The kind rides on the same side channel the kind
        SELECTOR of a variable declaration uses (``self._iface_prefix_kind``),
        because the return value is a single type keyword by contract and two
        of its callers pass it straight through.
        """
        self._iface_prefix_kind = 0
        tok = self.peek()
        if tok.kind != TokenKind.KEYWORD \
                or tok.value.upper() not in _TYPE_KEYWORDS:
            return None
        base = self.advance().value.upper()
        if base == "DOUBLE" and self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() == "PRECISION":
            self.advance()
            base = "DOUBLE PRECISION"
        # The kind/length selector.  CHARACTER's parenthesized form is its
        # LEN (a different type parameter, handled by the result-variable
        # declaration), so it keeps the plain skip below — the same split
        # ``_parse_typed_function`` makes for a typed header.
        if base != "CHARACTER" \
                and (self.peek().kind == TokenKind.DELIMITER
                     and self.peek().value == "("
                     or self.peek().value == "*"):
            # ``_parse_type_kind`` is the ONE scalar-kind reader: literal,
            # KIND() inquiry, positional and ``*N`` forms all go through it,
            # so an interface head folds exactly what a variable declaration
            # folds.  It consumes the selector itself.
            _kind, _kind_name, _kind_inquiry, _kind_expr = self._parse_type_kind(base)
            if _kind_name:
                # A SYMBOLIC selector cannot be folded before the unit's
                # PARAMETER table and USE imports exist; it rides on the
                # declaration instead, exactly as a variable's does.
                self._iface_prefix_kind_name = _kind_name
            else:
                self._iface_prefix_kind = _kind
        elif self.peek().kind == TokenKind.DELIMITER \
                and self.peek().value == "(":
            depth = 0
            while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                if self.peek().kind == TokenKind.DELIMITER:
                    if self.peek().value == "(":
                        depth += 1
                    elif self.peek().value == ")":
                        depth -= 1
                        if depth == 0:
                            self.advance()
                            break
                self.advance()
        elif self.peek().value == "*":
            self.advance()  # *
            if self.peek().kind == TokenKind.INTEGER_LIT:
                self._iface_prefix_kind = int(self.advance().value)
        # A folded KIND rides on the type TEXT (``REAL*8``), not on a side
        # map: ``proc_return_types`` is the single published statement of an
        # interface procedure's result type, and every reader hands the text
        # to ``FortranType.from_decl`` — which already understands the ``*N``
        # spelling.  A parallel ``proc_return_kinds`` map would be a second
        # snapshot of one declaration, and the two could drift.
        if self._iface_prefix_kind and base not in ("CHARACTER",
                                                    "DOUBLE PRECISION"):
            base = f"{base}*{self._iface_prefix_kind}"
        return base

    def _parse_interface_bind_c_name(self, proc_name: str = "") -> str:
        """After an interface procedure name, parse ``BIND(C, NAME='sym')``.

        Returns the C symbol name, or ``""`` when not a BIND(C) declaration.
        A bare ``BIND(C)`` — no ``NAME=`` clause — still HAS a C linker
        symbol: the Fortran name itself, lower-cased (F2018 18.3.1, the
        default ``binding-name``).  That is the same rule the DEFINITION side
        already applies (``lowering/unit_hir.unit_signature``:
        ``hu.bind_c_name or name.lower()``), so the interface and the emitted
        definition spell one symbol.  Returning ``""`` for the bare form made
        the interface look like a plain Fortran one, and a designator of it
        was then emitted with the Fortran mangling — ``f2c::c_funloc(fun_)``
        against a header declaring ``fun`` (gap_dg_c_ptr_tests_17).
        """
        # Skip the parameter list ``(args...)`` first — BIND follows it.
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            depth = 1
            while depth > 0 and self.peek().kind != TokenKind.EOF:
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == "(":
                    depth += 1
                elif self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == ")":
                    depth -= 1
                self.advance()
        # ``RESULT(name)`` may sit between the parameter list and BIND(C) —
        # ``FUNCTION strtod(s,e) RESULT(d) BIND(C, NAME="strtod")``.  Skip it
        # (recording the name on the caller's iface via ``self._iface_result``)
        # so BIND is still seen; without this the whole head opaquely failed
        # and the type fell to implicit.  RESULT is lexed as a KEYWORD (it is
        # in the reserved list), so both token kinds are accepted.
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) \
                and self.peek().value.upper() == "RESULT":
            self.advance()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                # Fortran has no reserved words, so a result may be NAMED
                # after a keyword — ``RESULT(out)`` lexes ``out`` as the
                # KEYWORD OUT.  Accepting only IDENTIFIER here dropped the
                # name, and the interface's result type then had nothing to
                # attach to (gap_dg_elemental_function_5).
                if self.peek().kind in (TokenKind.IDENTIFIER,
                                        TokenKind.KEYWORD):
                    self._iface_result = str(self.peek().value).lower()
                while self.peek().kind != TokenKind.EOF \
                        and not self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
        if not self.match(TokenKind.IDENTIFIER, "BIND") \
                and not (self.peek().kind == TokenKind.IDENTIFIER
                         and self.peek().value.upper() == "BIND"):
            return ""
        self.advance()  # BIND
        if not self.match(TokenKind.DELIMITER, "("):
            return ""
        self.advance()
        if not (self.peek().kind == TokenKind.IDENTIFIER
                and self.peek().value.upper() == "C"):
            return ""
        self.advance()  # C
        name = ""
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()
            if self.peek().kind == TokenKind.IDENTIFIER \
                    and self.peek().value.upper() == "NAME":
                self.advance()
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()
                    if self.peek().kind == TokenKind.STRING_LIT:
                        name = self.advance().value.strip("'\"")
        while not self.match(TokenKind.DELIMITER, ")") \
                and self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        # No NAME= clause: the C binding name defaults to the Fortran name
        # (F2018 18.3.1).  See the docstring.
        return name or proc_name.lower()

    def _skip_to_interface_proc_end(self, iface: InterfaceBlock,
                                    proc_name: str,
                                    result_name: str = "") -> None:
        """Skip an abstract interface procedure body up to ``END FUNCTION`` /
        ``END SUBROUTINE`` (the enclosing INTERFACE loop handles END
        INTERFACE itself), collecting BIND(C) parameter declarations.

        A BIND(C, NAME=...) interface procedure's C signature is needed to
        emit an exact C++ forward declaration (``void sym(int);``).  Its
        parameters are declared in the body as e.g. ``INTEGER(C_INT), VALUE
        :: N`` — parse those lines and record ``(name, cpp_type_str,
        is_value)`` on ``iface.bind_c_params[proc_name]``.

        *result_name* is the FUNCTION's result variable (``RESULT(d)`` or the
        function's own name): its body declaration is the RESULT's type, not a
        parameter, and is recorded on ``iface.bind_c_result``.
        """
        bind_c_proc = proc_name.lower() in (iface.bind_c_names or {})
        params = iface.bind_c_params.setdefault(proc_name.lower(), [])
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                return
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "END":
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD \
                        and self.peek().value.upper() in ("FUNCTION", "SUBROUTINE"):
                    self.advance()
                    self.skip_to_eol()
                    return
                if self.peek().kind in (TokenKind.EOL, TokenKind.EOF):
                    # A bare END is also a complete function/subroutine end
                    # statement (F2018 R1532/R1533).
                    self.skip_to_eol()
                    return
                # END TYPE / END ENUM close specification constructs inside
                # an interface body; they do not terminate its procedure.
                # Returning on END TYPE exposed the following TYPE(t) dummy
                # declaration to the enclosing interface loop, where it was
                # misread as a procedure type prefix and left an unowned
                # selector slot (reduced from gap_dg_bind_c_dts_5).
                self.skip_to_eol()
                continue
            # A NESTED interface block inside this procedure's body::
            #
            #     module subroutine b(x, f)
            #       integer, intent(inout) :: x
            #       interface
            #         pure function f(x) result(r)
            #           real, intent(in) :: x
            #           real :: r
            #         end function f
            #       end interface
            #     end subroutine b
            #
            # F2018 15.4.3.2: an interface body IS the procedure's
            # declaration, so this nested block is the declaration of the
            # PROCEDURE dummy ``f`` — the block's own procedure name is the
            # dummy's name, and its body is the interface ``f`` is called
            # through.  Skipped line by line (the old behaviour) it produced
            # two measured errors at once: ``f`` was left UNTYPED, so the
            # actual for it was passed as a scalar object instead of a code
            # address, and the block's own ``real :: r`` was read as a
            # declaration of THIS procedure's dummy ``r``, which ``b`` does
            # not have (gap_dg_pure_formal_proc_4).
            if (self.peek().kind == TokenKind.KEYWORD
                    and self.peek().value.upper() == "INTERFACE") \
                    or (self.peek().kind == TokenKind.IDENTIFIER
                        and str(self.peek().value).upper() == "ABSTRACT"
                        and self.pos + 1 < len(self.tokens)
                        and self.tokens[self.pos + 1].kind == TokenKind.KEYWORD
                        and self.tokens[self.pos + 1].value.upper() == "INTERFACE"):
                if str(self.peek().value).upper() == "ABSTRACT":
                    self.advance()  # ABSTRACT
                nested = self.parse_interface()
                # The declaration travels with the block that contains it, so
                # every scan that reads interface blocks by name (the one
                # ``hir.iface_dummies`` owns) finds ``f``'s signature.
                iface.nested.append(nested)
                _order = [d for d, _a in (iface.proc_params or {})
                          .get(proc_name.lower(), [])]
                for _np in (nested.procedures or []):
                    _low = str(_np).lower()
                    if _low in _order:
                        # A dummy procedure's declared type: its interface is
                        # the named one, exactly as ``procedure(f) :: f``
                        # spells it (F2018 R1512 proc-interface).
                        iface.proc_param_types.setdefault(
                            proc_name.lower(), {}).setdefault(
                                _low, f"PROCEDURE({_low})")
                continue
            if bind_c_proc:
                decl = self._parse_interface_bind_c_decl()
                if decl is not None:
                    dname, dcpp, dvalue = decl
                    if result_name and dname == result_name:
                        # The FUNCTION's result variable — its declared type is
                        # the procedure's return type, not an argument's.
                        iface.bind_c_result[proc_name.lower()] = dcpp
                    else:
                        params.append((dname, dcpp, dvalue))
                    continue
            # Recover USE statements inside the interface procedure body:
            # they are the file's real module dependencies (MYSTRAN
            # *_Interface.f90 declare ``INTERFACE SUBROUTINE ... USE
            # MODULE ...``).  parse_use consumes the whole logical line
            # (continuations included), so collecting it here both keeps the
            # dependency edge and advances the token stream correctly.
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "USE":
                use = self.parse_use()
                if use is not None and use.module_name:
                    iface.uses.add(use.module_name.lower())
                continue
            # A dummy's own declaration in an interface body (F2018 15.4.3)
            # is the procedure's statement of that dummy's attributes —
            # ``type(json_value),pointer,intent(in) :: p``.  Recorded against
            # the head's dummy order (see ``proc_params``); a declaration
            # naming anything else (a local, or the FUNCTION's result) only
            # matches no head name and is ignored.
            dummy_decl = self._parse_interface_dummy_decl(iface, proc_name)
            if dummy_decl is not None:
                self._record_interface_dummy_attrs(
                    iface, proc_name, dummy_decl[0], dummy_decl[1])
                _pt = iface.proc_param_types.setdefault(
                    proc_name.lower(), {})
                _pr = iface.proc_param_ranks.setdefault(
                    proc_name.lower(), {})
                _pl = iface.proc_param_lengths.setdefault(
                    proc_name.lower(), {})
                _pd = iface.proc_param_dims.setdefault(
                    proc_name.lower(), {})
                for _dn in dummy_decl[0]:
                    if len(dummy_decl) > 5 and _dn in dummy_decl[5]:
                        _pd.setdefault(_dn, dummy_decl[5][_dn])
                for _dn in dummy_decl[0]:
                    _pt.setdefault(_dn, dummy_decl[2])
                    _pr.setdefault(_dn, dummy_decl[3].get(_dn, 0))
                    if len(dummy_decl) > 4 and _dn in dummy_decl[4]:
                        _pl.setdefault(_dn, dummy_decl[4][_dn])
                if (result_name and result_name in dummy_decl[0]
                        and proc_name.lower() not in iface.proc_return_types):
                    # The FUNCTION's RESULT declaration states the
                    # procedure's result type (the head may be bare).
                    iface.proc_return_types[proc_name.lower()] = dummy_decl[2]
                continue
            self.skip_to_eol()

    def _parse_interface_dummy_names(self) -> List[str]:
        """Consume an interface procedure head's ``(a, b, ...)`` dummy list.

        The head's parenthesized list IS the dummy-argument list, in
        position order (F2018 R1521), and that order is what a call site
        indexes by — so it is captured here rather than recovered from the
        body declarations, whose order and completeness the standard does not
        fix.  Consumes exactly the one parenthesized group; returns the
        lowercased names (``[]`` when the head has no list).
        """
        if not self.match(TokenKind.DELIMITER, "("):
            return []
        self.advance()  # (
        names: List[str] = []
        depth = 1
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == "(":
                depth += 1
            elif tok.kind == TokenKind.DELIMITER and tok.value == ")":
                depth -= 1
                if depth == 0:
                    self.advance()  # )
                    break
            elif depth == 1 and tok.kind in (TokenKind.IDENTIFIER,
                                            TokenKind.KEYWORD):
                # A dummy name, e.g. ``p`` or a KEYWORD-lexed name such as
                # ``data``; a bare ``*`` (alternate-return) is a DELIMITER
                # and contributes no name.
                names.append(tok.value.lower())
            self.advance()
        return names

    def _iface_decl_char_length(self, toks: List[Any]) -> int:
        """CHARACTER LEN from the tokens following the CHARACTER keyword.

        Returns ``-1`` assumed (``len=*`` / ``*(*)``), ``-2`` deferred
        (``len=:``), a positive width for a literal length, and ``0`` when
        the length cannot be folded here (a named constant).  Only the LEN
        type parameter is read; a KIND selector is a separate parameter and
        is not part of the value's width.
        """
        if not toks:
            return 0                      # plain CHARACTER is length 1
        j = 0
        if toks[j].kind == TokenKind.OPERATOR and toks[j].value == "*":
            j += 1
            if j < len(toks) and toks[j].kind == TokenKind.INTEGER_LIT:
                return int(toks[j].value)
            if j < len(toks) and toks[j].kind == TokenKind.DELIMITER \
                    and toks[j].value == "(":
                # ``*(*)`` — assumed length; ``*(*)`` carries no KIND.
                for t in toks[j:]:
                    if t.kind == TokenKind.OPERATOR and t.value == "*":
                        return -1
                    if t.kind == TokenKind.DELIMITER and t.value == ")":
                        break
                return 0
            return -1
        if toks[j].kind != TokenKind.DELIMITER or toks[j].value != "(":
            return 0
        # Inside the group: ``LEN=x``, or a bare first positional item, which
        # is the LEN (``CHARACTER(4)``, ``CHARACTER(10, KIND=1)``).
        j += 1
        while j < len(toks):
            t = toks[j]
            if t.kind == TokenKind.DELIMITER and t.value == ")":
                return 0
            is_len_key = (t.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                          and str(t.value).upper() == "LEN")
            if not is_len_key and j > 1:
                # A later positional item is a KIND, not the LEN.
                return 0
            if is_len_key:
                j += 1
                if j < len(toks) and toks[j].kind == TokenKind.OPERATOR \
                        and toks[j].value == "=":
                    j += 1
            if j < len(toks):
                v = toks[j]
                if v.kind == TokenKind.OPERATOR and v.value == "*":
                    return -1
                if v.kind == TokenKind.DELIMITER and v.value == ":":
                    return -2
                if v.kind == TokenKind.INTEGER_LIT:
                    return int(v.value)
            return 0
        return 0

    def _parse_interface_dummy_decl(self, iface: InterfaceBlock,
                                    proc_name: str
                                    ) -> Optional[Tuple[List[str], List[str],
                                                        str,
                                                        Dict[str, int],
                                                        Dict[str, int],
                                                        Dict[str, list]]]:
        """Parse one interface body declaration line's names and attributes.

        Matches ``[type-spec] [, attr]... :: name[, name]...`` — the form an
        interface body declares its dummies in.  Returns
        ``(lowercased names, uppercased attribute words, type text,
        {name: rank})`` or ``None`` when the line is not a type declaration
        (``IMPLICIT NONE``, ``USE``, a comment line, ...).  Type-spec
        selectors (``(KIND)``, ``*N``) and
        attribute arguments (``INTENT(IN)``) are consumed but not reported:
        only the attribute WORDS are, since a dummy's ABI object is decided
        by what the dummy declares about itself (POINTER / ALLOCATABLE).

        Consumes the whole line (like ``_parse_interface_bind_c_decl``), so
        the caller's own ``skip_to_eol`` is a no-op after a match.
        """
        toks: List[Any] = []
        toks_start = self.pos
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            toks.append(self.peek())
            self.advance()
        if not toks:
            return None
        first = toks[0]
        if first.kind != TokenKind.KEYWORD \
                or first.value.upper() not in _TYPE_KEYWORDS:
            return None
        i = 1
        # CHARACTER's LEN type parameter, which is part of the dummy's TYPE
        # (unlike an attribute): ``len=*`` assumed (-1), ``len=:`` deferred
        # (-2), ``*N`` / ``len=N`` / ``(N)`` a fixed width.  A separate module
        # procedure body writes no declaration of its own, so the interface's
        # is the only statement of the dummy's width
        # (gap_dg_module_procedure_4).
        char_len = 0
        if first.value.upper() == "CHARACTER":
            char_len = self._iface_decl_char_length(toks[1:])
        # type-spec selector: (KIND) / (LEN=*) ...  or *N
        #
        # The KIND is part of the type (F2018 7.4.4.2), so it rides on the
        # returned type TEXT (``REAL*8``) rather than being skipped: the third
        # element of this tuple is the ONE published statement of what this
        # declaration says the entity IS, and every reader hands it to
        # ``FortranType.from_decl`` — which understands ``*N``.  Dropping the
        # selector made ``real(kind=8) :: a`` inside an INTERFACE body a
        # default-width REAL, so a call THROUGH the dummy was cast to a
        # 4-byte-result function pointer and read half of an 8-byte value
        # (measured: gap_dg_interface_19).  CHARACTER keeps its own path:
        # its parenthesized specifier is the LEN, already read above.
        _decl_type = first.value.upper()
        if _decl_type != "CHARACTER" \
                and i < len(toks) and toks[i].kind == TokenKind.DELIMITER \
                and toks[i].value == "(":
            _inner = [t.value for t in toks[i + 1:i + 4]]
            _num = None
            _sym = ""
            if _inner and _inner[0].upper() in ("KIND", "KIND="):
                _rest = [v for v in _inner[1:] if v not in ("=", "KIND")]
                if _rest and str(_rest[0]).isdigit():
                    _num = int(_rest[0])
                elif _rest and str(_rest[0]).isidentifier():
                    _sym = str(_rest[0]).upper()
            elif _inner and str(_inner[0]).isdigit():
                _num = int(_inner[0])
            elif _inner and str(_inner[0]).isidentifier() \
                    and str(_inner[0]).upper() not in ("KIND", "LEN"):
                # A NAMED kind selector — ``complex(dp) :: ugly(n)`` — is the
                # same kind parameter spelled symbolically (F2018 R705:
                # ``kind-param`` is a digit-string OR a named constant).  The
                # numeric spellings above ride on the type TEXT as ``BASE*N``,
                # the one published statement of what this declaration says
                # the entity IS; the symbolic one rides on the same text as
                # ``BASE(NAME)`` so that it is not DROPPED, and the pass that
                # owns the PARAMETER tables (``KindResolutionPass``) folds it
                # to ``BASE*N`` once the name means something.  Dropped, the
                # result declaration of an interface body stated a
                # default-width COMPLEX and the array result temp the caller
                # built for it was half the callee's element width — measured
                # on gap_dg_mapping_1, whose ``complex(dp) :: ugly(3*n+2)``
                # came out ``f2c::array<f2c_c8>`` against the callee's
                # ``f2c_c16`` and corrupted the heap.
                _sym = str(_inner[0]).upper()
            if _num:
                _decl_type = f"{_decl_type}*{_num}"
            elif _sym:
                _decl_type = f"{_decl_type}({_sym})"
        if i < len(toks) and toks[i].kind == TokenKind.DELIMITER \
                and toks[i].value == "(":
            depth = 0
            while i < len(toks):
                if toks[i].kind == TokenKind.DELIMITER and toks[i].value == "(":
                    depth += 1
                elif toks[i].kind == TokenKind.DELIMITER and toks[i].value == ")":
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                i += 1
        elif i < len(toks) and toks[i].value == "*":
            i += 1
            if i < len(toks) and toks[i].kind == TokenKind.INTEGER_LIT:
                if _decl_type == first.value.upper():
                    _decl_type = f"{_decl_type}*{toks[i].value}"
                i += 1
        attrs: List[str] = []
        # Rank of a ``DIMENSION(:,:)`` attribute's own shape, when the
        # declaration writes the dummy's rank as an ATTRIBUTE rather than on
        # the entity (``class(*), dimension(:) :: x`` vs ``class(*) :: x(:)``).
        dim_rank = 0
        while i < len(toks):
            t = toks[i]
            if t.kind == TokenKind.DELIMITER and t.value == ":" \
                    and i + 1 < len(toks) \
                    and toks[i + 1].kind == TokenKind.DELIMITER \
                    and toks[i + 1].value == ":":
                i += 2
                break
            if t.kind == TokenKind.DELIMITER and t.value == "(":
                # An attribute's own argument list — INTENT(IN), DIMENSION(3).
                depth = 0
                commas = 0
                while i < len(toks):
                    if toks[i].kind == TokenKind.DELIMITER \
                            and toks[i].value == "(":
                        depth += 1
                    elif toks[i].kind == TokenKind.DELIMITER \
                            and toks[i].value == ")":
                        depth -= 1
                        if depth == 0:
                            i += 1
                            break
                    elif toks[i].kind == TokenKind.DELIMITER \
                            and toks[i].value == "," and depth == 1:
                        commas += 1
                    i += 1
                if attrs and attrs[-1] == "DIMENSION":
                    dim_rank = commas + 1
                continue
            if t.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                # The attribute list is a fixed vocabulary (R802/R803): the
                # first word that is NOT one of them starts the entity list.
                # Without this test the scan consumed ``arg`` in
                # ``character(len=*) arg(:)`` — a declaration written without
                # ``::``, which R803 makes optional — as a stray attribute and
                # the entity list came out empty, so the dummy had no
                # declaration at all (gap_dg_module_procedure_4).
                if t.value.upper() not in _IFACE_DECL_ATTR_WORDS:
                    break
                attrs.append(t.value.upper())
            i += 1
        # Each entity's own shape (``x(:)`` → rank 1, ``x(:,:)`` → rank 2),
        # falling back to a DIMENSION attribute's shape.  A dummy's RANK is a
        # fact of THIS declaration: a caller binding an actual to it needs it
        # to build the right array descriptor (``class(*)`` dummy).
        names: List[str] = []
        ranks: Dict[str, int] = {}
        dims: Dict[str, List[Any]] = {}
        k = i
        while k < len(toks):
            t = toks[k]
            next_k = k + 1
            if t.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                _name = t.value.lower()
                _rank = 0
                if k + 1 < len(toks) \
                        and toks[k + 1].kind == TokenKind.DELIMITER \
                        and toks[k + 1].value == "(":
                    _depth = 0
                    _commas = 0
                    j = k + 1
                    while j < len(toks):
                        if toks[j].kind == TokenKind.DELIMITER \
                                and toks[j].value == "(":
                            _depth += 1
                        elif toks[j].kind == TokenKind.DELIMITER \
                                and toks[j].value == ")":
                            _depth -= 1
                            if _depth == 0:
                                break
                        elif toks[j].kind == TokenKind.DELIMITER \
                                and toks[j].value == "," and _depth == 1:
                            _commas += 1
                        j += 1
                    _rank = _commas + 1
                    # The declaration entity is the name before this group.
                    # Names inside a specification expression such as
                    # ``y(size(x,1), size(x,1))`` are references, not further
                    # entity declarators. Skip the complete balanced group.
                    next_k = j + 1
                names.append(_name)
                ranks[_name] = _rank or dim_rank
                # The SHAPE, not only its rank: ``a(:)`` and ``a(3:)`` are
                # both rank 1 but the lower bound is part of the dummy's
                # declaration (F2018 15.4.3.2), and a body reconstructed from
                # this interface must reproduce it.  The bounds are a full
                # Fortran expression (F2018 8.5.8.2), so they are read by the
                # declaration path's own dimension parser — the ONE authority
                # for that grammar — on a rewind to this entity's ``(``.
                # Flattening the tokens to strings (`_dims_from_spec`) lost
                # the expression: a RESULT declared ``real :: z(n+1)`` came
                # back as a three-item bound list and its extent could not be
                # rendered (gap_dg_pr96087).
                if k + 1 < len(toks) \
                        and toks[k + 1].kind == TokenKind.DELIMITER \
                        and toks[k + 1].value == "(":
                    _spec_pos = toks_start + k + 1
                    _after = self.pos
                    self.pos = _spec_pos
                    dims[_name] = self._parse_var_dims(
                        owner=iface, field_key="proc_param_dims",
                        field_path_prefix=(proc_name.lower(), _name))
                    self.pos = _after
                elif dim_rank:
                    dims[_name] = [[":"] for _ in range(dim_rank)]
            k = next_k
        if not names:
            return None
        # The declared TYPE, in the spelling the declaration layer takes
        # (``INTEGER``, ``CLASS(*)``, ``TYPE(t)``).  A FUNCTION's RESULT
        # variable is declared this way inside a bare interface body, and
        # that declaration is the only place the procedure's result type is
        # written down (F2018 15.4.3.2) — dropping it left ``PROCEDURE(iface)``
        # dummies with no result type at all.
        # The selector is the parenthesized group right after the keyword
        # (the scan above ends ``i`` after it), never the attributes.
        type_text = _decl_type
        if type_text in ("CLASS", "TYPE") and len(toks) > 2 \
                and toks[1].kind == TokenKind.DELIMITER and toks[1].value == "(":
            close = next((k for k in range(2, len(toks))
                          if toks[k].kind == TokenKind.DELIMITER
                          and toks[k].value == ")"), None)
            if close is not None:
                inner = "".join(t.value for t in toks[2:close])
                type_text = f"{type_text}({inner})"
        return names, attrs, type_text, ranks, ({
            n: char_len for n in names} if char_len else {}), dims

    @staticmethod
    def _record_interface_dummy_attrs(iface: "InterfaceBlock", proc_name: str,
                                      names: List[str],
                                      attrs: List[str]) -> None:
        """Merge a body declaration's attributes onto the head's dummy list.

        Only names the head already declared as dummies are updated, so the
        FUNCTION's result variable and any body-local declaration leave
        ``proc_params`` untouched; the head's order is preserved.
        """
        entry = (iface.proc_params or {}).get(proc_name.lower())
        if entry is None:
            return
        for idx, (dname, dattrs) in enumerate(entry):
            if dname in names:
                entry[idx] = (dname, tuple(dict.fromkeys(
                    list(dattrs) + list(attrs))))

    def _parse_interface_bind_c_decl(self) -> Optional[Tuple[str, str, bool]]:
        """Parse one BIND(C) interface body declaration line.

        Matches ``TYPE(KIND), [attrs,] VALUE :: name`` (e.g. ``INTEGER(C_INT),
        VALUE :: N``).  Returns ``(name, cpp_type_str, is_value)`` or ``None``
        when the line is not such a declaration.  Whether the declared name is
        an argument or the FUNCTION's RESULT is decided by the caller, which
        holds the result name (``_skip_to_interface_proc_end``).
        """
        toks = []
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            toks.append(self.peek())
            self.advance()
        if not toks:
            return None
        first = toks[0]
        if first.kind != TokenKind.KEYWORD \
                or first.value.upper() not in (
                    "INTEGER", "REAL", "CHARACTER", "LOGICAL", "TYPE"):
            return None
        base = first.value.upper()
        i = 1
        kind_val = None
        sel_name = ""   # the identifier inside the parens: a KIND or a TYPE name
        # KIND selector: (C_INT) / (4) / *8; or a TYPE selector: type(c_ptr)
        if i < len(toks) and toks[i].kind == TokenKind.DELIMITER \
                and toks[i].value == "(":
            j = i + 1
            if j < len(toks) and toks[j].kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                sel_name = toks[j].value.lower()
                # ``KIND=<value>``: the kind's NAME is not ``kind`` but what
                # follows the '=' (``character(kind=c_char)``).  A bare
                # ``(c_int)`` / ``type(c_ptr)`` states the name directly.
                if sel_name == "kind" and j + 2 < len(toks) \
                        and toks[j + 1].kind == TokenKind.OPERATOR \
                        and toks[j + 1].value == "=" \
                        and toks[j + 2].kind in (
                            TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    sel_name = toks[j + 2].value.lower()
                from src.intrinsics import intrinsic_module_kind
                kind_val = intrinsic_module_kind(sel_name)
            elif j < len(toks) and toks[j].kind == TokenKind.INTEGER_LIT:
                try:
                    kind_val = int(toks[j].value)
                except ValueError:
                    kind_val = None
            # skip to matching )
            i += 1  # consume '(' — depth starts at 1 for the opened paren
            depth = 1
            while i < len(toks) and depth > 0:
                if toks[i].kind == TokenKind.DELIMITER and toks[i].value == "(":
                    depth += 1
                elif toks[i].kind == TokenKind.DELIMITER \
                        and toks[i].value == ")":
                    depth -= 1
                i += 1
        # attributes between type and '::'
        is_value = False
        is_const = False
        varname = ""
        _attr_start = i
        while i < len(toks):
            t = toks[i]
            if t.kind == TokenKind.IDENTIFIER \
                    and t.value.upper() == "VALUE":
                is_value = True
            elif t.value.upper() == "IN" and not is_const \
                    and t.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                # ``INTENT(IN)`` abbreviates to ATTR ``IN`` → ``const`` at the
                # C boundary, so the emitted prototype matches the C
                # declaration (``strtod(const char*, char**)``) rather than
                # conflicting with it.
                is_const = True
            elif t.kind == TokenKind.DELIMITER and t.value == ":" \
                    and i + 1 < len(toks) \
                    and toks[i + 1].kind == TokenKind.DELIMITER \
                    and toks[i + 1].value == ":":
                # '::' — variable name follows
                if i + 2 < len(toks) \
                        and toks[i + 2].kind == TokenKind.IDENTIFIER:
                    varname = toks[i + 2].value
                break
            i += 1
        if not varname:
            # IMPLICIT-STYLE declaration: the double colon is optional
            # (F2018 R801), and a BIND(C) interface body commonly writes the
            # FUNCTION's result this way (``INTEGER(c_int) liter_cb``).  The
            # line was then dropped entirely, so the result type had no
            # statement at all and the call site cast the C symbol to
            # ``void(...)``: the value of ``WRITE(*,*) liter_cb(x)`` was lost
            # (measured: gap_dg_bind_c_dts_5).  The declared NAME is the last
            # non-attribute identifier after the type selector — the
            # selector's own tokens are before ``_attr_start``.
            for _t in reversed(toks[_attr_start:]):
                if _t.kind != TokenKind.IDENTIFIER:
                    continue
                if _t.value.upper() in _IFACE_DECL_ATTRS:
                    continue
                varname = _t.value
                break
        if not varname:
            return None
        # C type of the parameter at the C boundary.  The BIND(C) interface IS
        # the C declaration (F2018 18.3.1), so every interoperable dummy maps
        # to a C type here — the parameter type is a POINTER to it (non-VALUE
        # crosses by address), which is why array-shaped and scalar forms agree.
        if base == "TYPE":
            # type(c_ptr) -> void* (an opaque pointer; the C form IS the
            # pointer, so the parameter type is void* itself).
            if sel_name == "c_ptr":
                cpp = "void*"
            else:
                return None
        elif base == "INTEGER":
            cpp = f"f2c_i{kind_val if kind_val else 4}"
        elif base == "REAL":
            cpp = f"f2c_r{kind_val if kind_val else 4}"
        elif base == "LOGICAL":
            cpp = f"f2c_i{kind_val if kind_val else 4}"
        elif base == "CHARACTER":
            # character(kind=c_char) -> C char (an array dummy is a pointer to
            # its ELEMENT).  This is the VALUE type; the caller adds the '*' a
            # non-VALUE dummy crosses by.
            if sel_name in ("c_char", "char"):
                cpp = "char"
            else:
                return None
        else:
            return None
        # INTENT(IN) → ``const`` at the C boundary (the pointee is read-only),
        # so a `character(kind=c_char), intent(in)` emits `const char` — which
        # is what makes the derived prototype match the C declaration.
        if is_const and base != "TYPE":
            cpp = f"const {cpp}"
        return (varname.lower(), cpp, is_value)

    def _parse_interface_header(self) -> str:
        """Parse ``INTERFACE [name]`` / ``INTERFACE OPERATOR(+)``; returns name."""
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        elif (self.peek().kind == TokenKind.KEYWORD and
              self.peek().value.upper() in ("OPERATOR", "ASSIGNMENT")):
            kind = self.advance().value.upper()  # OPERATOR or ASSIGNMENT
            name = kind.lower()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()  # consume (
                op_tok = self.peek()
                if op_tok.kind == TokenKind.OPERATOR:
                    self.advance()
                    name = f"{kind.lower()}({op_tok.value})"
                self.expect(TokenKind.DELIMITER, ")")
        elif self.peek().kind == TokenKind.KEYWORD:
            # Fortran reserves no name (F2018 6.3.2), so a generic interface
            # may be called after any intrinsic keyword — ``INTERFACE LEN``
            # is the standard's own example of a generic interface.  Reading
            # only an IDENTIFIER dropped the name (the block then registered
            # as a NAMELESS interface and every reference to ``len`` stayed
            # spelled as the intrinsic, so a user-defined ``len`` emitted
            # ``f2c::len<T>(...)`` against a derived-type argument:
            # gap_dg_allocate_with_source_24).
            name = self.advance().value
            # A DEFINED-I/O generic-spec (F2018 R501) written as an INTERFACE
            # BLOCK: ``interface write(formatted)`` / ``interface read(..)``.
            # The parenthesised mode is part of the generic-spec itself, so
            # the name has to carry it — dropping it made the block
            # indistinguishable from an ordinary generic named ``write``, and
            # the defined-I/O lookup (which keys on the full spelling, the
            # same way ``generic :: write(formatted)`` records it) found
            # nothing: ``write (10,'(dt)') more1`` then transferred the
            # object's COMPONENTS instead of calling its procedure
            # (measured: gap_dg_dtio_4).
            if (str(name).lower() in ("read", "write")
                    and self.peek().kind == TokenKind.DELIMITER
                    and self.peek().value == "("):
                self.advance()  # '('
                if self.peek().kind in (TokenKind.IDENTIFIER,
                                        TokenKind.KEYWORD):
                    name = (f"{str(name).lower()}("
                            f"{str(self.advance().value).lower()})")
                self.expect(TokenKind.DELIMITER, ")")
        self.skip_to_eol()
        return name

    def _skip_interface_end(self) -> bool:
        """Consume an ``END INTERFACE [name]`` line; True if the interface ended."""
        if not self.match(TokenKind.KEYWORD, "END"):
            return False
        # Peek past END without consuming unless this is END INTERFACE.
        nxt = self.tokens[self.pos + 1] \
            if self.pos + 1 < len(self.tokens) else None
        if nxt is None or not (nxt.kind == TokenKind.KEYWORD
                               and nxt.value.upper() == "INTERFACE"):
            return False
        self.advance()  # END
        self.advance()  # INTERFACE
        if self.peek().kind == TokenKind.IDENTIFIER:
            self.advance()
        self.skip_to_eol()
        return True

    # ── USE statement ─────────────────────────────────────────

    def parse_use(self) -> UseStmt:
        """Parse USE statement.
        
        Syntax:
            USE module_name
            USE module_name, rename_list
            USE module_name, ONLY: only_list
            USE [, INTRINSIC | NON_INTRINSIC] :: module_name [, ONLY: only_list]

        where rename_list/only_list items:
            name
            local_name => original_name
        """
        self.advance()  # consume USE
        self.skip_eol()
        
        module_name = ""
        only_flag = False
        rename_pairs = []

        # A lone ``::`` separator before the module name (``USE :: test``).
        # R1109 attaches it to the module-nature clause, but the reference
        # compiler accepts it on its own, and the source that writes this
        # spelling is valid there — reading the ':' as the start of the
        # rename list left ``module_name`` EMPTY, so every name the module
        # exports became invisible to the using unit (gap_dg_proc_ptr_41:
        # ``use :: test`` hid the generic ``generic_name_get_proc_ptr``).
        if (self.match(TokenKind.DELIMITER, ":")
                and self._peek_next_kind() == TokenKind.DELIMITER
                and self._peek_next_value() == ":"):
            self.advance()  # consume ':'
            self.advance()  # consume ':'

        # Optional ", INTRINSIC" / ", NON_INTRINSIC" module-nature clause
        # (USE, INTRINSIC :: IEEE_ARITHMETIC, ONLY: ...).  Only a comma
        # immediately followed by INTRINSIC/NON_INTRINSIC belongs to the
        # module-nature form; any other comma starts the rename/ONLY list.
        if self.match(TokenKind.DELIMITER, ","):
            nk = self._peek_next_kind()
            nv = self._peek_next_value()
            if nk in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) \
                    and (nv or "").upper() in ("INTRINSIC", "NON_INTRINSIC"):
                self.advance()  # consume ','
                self.advance()  # consume module-nature keyword
                # Optional '::' separator (lexed as two ':' delimiter tokens).
                if (self.match(TokenKind.DELIMITER, ":")
                        and self._peek_next_kind() == TokenKind.DELIMITER
                        and self._peek_next_value() == ":"):
                    self.advance()  # consume ':'
                    self.advance()  # consume ':'
            else:
                only_flag, rename_pairs = self._parse_use_rename_list()
        
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            module_name = self.advance().value.upper()
        
        # Check for comma-separated clauses
        if self.match(TokenKind.DELIMITER, ","):
            only_flag, rename_pairs = self._parse_use_rename_list()
        
        self.skip_to_eol()
        
        node = UseStmt(
            module_name=module_name,
            only_flag=only_flag,
            rename_pairs=rename_pairs
        )
        return node

    def _parse_use_rename_list(self) -> tuple:
        """Parse a USE comma-clause (rename/ONLY list); returns (only, pairs)."""
        only_flag = False
        rename_pairs = []
        self.advance()  # consume ','
        self.skip_eol()
        # Check for ONLY:
        if self.match(TokenKind.KEYWORD, "ONLY"):
            self.advance()  # consume ONLY
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()  # consume ':'
            only_flag = True
        self.skip_eol()
        # Parse rename/only list.
        while True:
            if self.peek().kind in (TokenKind.EOL, TokenKind.EOF):
                break
            if self.match(TokenKind.KEYWORD, "END"):
                break  # end of statement
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name1 = self._parse_use_name()
                if not name1:
                    break
                # Check for => (rename).
                if (self.match(TokenKind.OPERATOR, "=")
                        and self._peek_next_kind() == TokenKind.OPERATOR
                        and self._peek_next_value() == ">"):
                    self.advance()  # consume '='
                    self.advance()  # consume '>'
                    original_name = self._parse_use_name()
                    rename_pairs.append((name1, original_name))
                else:
                    rename_pairs.append((name1, name1))  # simple name
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()  # consume ','
                continue
            break
        return only_flag, rename_pairs

    def _parse_use_name(self) -> str:
        """One use-name / rename target (F2018 R1109, R1110, R1111).

        A list item is a plain name OR a GENERIC-SPEC — ``operator(.op.)``,
        ``operator(+)``, ``assignment(=)`` — on either side of ``=>``.  The
        recorded spelling is the name the DECLARATION carries
        (``_parse_interface_header`` and ``operator_name`` state the same
        rule), so a renamed operator resolves under the name a module-level
        ``INTERFACE OPERATOR(.op.)`` declared.  Reading only the leading
        keyword left the rest of the list unparsed: the statement ended at
        the first ``(`` and the whole program unit was lost
        (gap_dg_use_10).
        """
        tok = self.peek()
        nxt = self.tokens[self.pos + 1] \
            if self.pos + 1 < len(self.tokens) else None
        if (tok.kind == TokenKind.KEYWORD
                and str(tok.value).upper() in ("OPERATOR", "ASSIGNMENT")
                and nxt is not None
                and nxt.kind == TokenKind.DELIMITER and nxt.value == "("):
            kind = str(self.advance().value).upper()
            self.advance()  # '('
            spec = ""
            if self.peek().kind in (TokenKind.OPERATOR, TokenKind.DELIMITER,
                                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                spec = str(self.peek().value)
                if self.peek().kind != TokenKind.DELIMITER or spec not in "()":
                    self.advance()
            self.match(TokenKind.DELIMITER, ")")
            self.advance()  # ')' — match() only peeks
            if kind == "ASSIGNMENT":
                return f"assignment({spec.lower()})"
            from src.lexer.lexer import operator_name
            return operator_name(spec)
        return str(self.advance().value)

    # ── Statements ─────────────────────────────────────────────

    def _reassemble_spaced_keyword(self) -> None:
        """Collapse a run of adjacent identifier tokens into a keyword.

        Fixed-format Fortran is whitespace-insensitive, so a statement like
        ``C O N T I N U E`` (or ``CONTINU E``) lexes as separate identifier
        tokens but is semantically the ``CONTINUE`` keyword.  When the token
        at the current position is an identifier and the run of consecutive
        identifier tokens spells a Fortran keyword, the run is replaced in
        place by a single KEYWORD token.  Otherwise nothing changes.
        """
        toks = self.tokens
        if self.pos >= len(toks) or toks[self.pos].kind != TokenKind.IDENTIFIER:
            return
        end = self.pos
        chars = []
        while end < len(toks) and toks[end].kind == TokenKind.IDENTIFIER:
            chars.append(toks[end].value)
            end += 1
        if end - self.pos < 2:
            return
        joined = ''.join(chars).upper()
        if joined not in FORTRAN_KEYWORDS:
            return
        first = toks[self.pos]
        toks[self.pos] = Token(TokenKind.KEYWORD, joined,
                               line=first.line, col=first.col,
                               source_file=first.source_file)
        del toks[self.pos + 1:end]

    def _consume_stmt_label(self) -> int:
        """Pre-consume a statement label (LABEL token or free-form
        INTEGER_LIT at statement start), mirroring ``_parse_do_body`` and the
        top-level loop.  Block bodies (IF/ELSE/SELECT/WHERE/FORALL) must use
        this so labeled statements keep their GOTO target instead of the label
        being consumed and discarded (or looping forever on INTEGER_LIT)."""
        if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            return int(self.advance().value)
        return 0

    @staticmethod
    def _attach_label(stmt: Any, label: int) -> None:
        """Attach a pre-consumed statement label to ``stmt`` (or to each
        element when ``stmt`` is a list, e.g. a multi-block COMMON)."""
        if not label or stmt is None:
            return
        if isinstance(stmt, (list, tuple)):
            for s in stmt:
                if s is not None:
                    s.label = label
        else:
            stmt.label = label

    def _parse_body_stmt(self) -> Tuple[int, str, Optional[ASTNode]]:
        """One statement of a construct BODY: its label, name, and node.

        F2018 R1116 (and R1113, R1123, ...) makes a construct NAMED by a
        ``name:`` prefix on its first statement, and a construct may be nested
        in any body.  Every body loop therefore owes the same three steps in
        the same order — statement label, construct name, statement — and this
        is the one place that states them.  A loop that parsed the statement
        directly read the prefix's identifier as a statement of its own: a
        nested ``INNER: select rank (x)`` never became a construct, its
        branches attached to the ENCLOSING one and the enclosing ``rank
        default`` body was replaced (measured: gap_dg_select_rank_1), and
        ``wh: where (a>0)`` emitted an ``Identifier`` statement before the
        WHERE (probe, this round).

        The returned name is only meaningful for a node that carries one
        (``DoLoop.construct_name``); elsewhere the prefix is consumed so the
        parse continues at the construct's own keyword, which is what the
        construct parser reads to build the node.
        """
        label = self._consume_stmt_label()
        name = self._try_parse_construct_name()
        return label, name, self.parse_statement()

    @staticmethod
    def _attach_construct_name(stmt: Any, name: str) -> None:
        """Record a construct name on the node whose field states it.

        ``DoLoop`` is the one node that carries ``construct_name`` — the
        others do not need it (the prefix is consumed exactly so the
        construct's own keyword is what the construct parser reads next, and
        the ``END <KIND> <name>`` terminator is matched by kind).  Keeping the
        assignment here rather than at each body loop is what lets one helper
        serve every body.
        """
        if name and isinstance(stmt, DoLoop):
            stmt.construct_name = name

    def parse_statement(self) -> Optional[ASTNode]:
        """Parse a single statement (stamping source position onto the node).

        The statement's source line/col is captured from the leading token so
        HIR/diagnostic passes can render source excerpts (audit finding #6).
        """
        start_tok = self.peek()
        stmt = self._parse_statement_inner()
        if stmt is not None:
            self._stamp_source_position(stmt, start_tok)
        return stmt

    def _stamp_source_position(self, node: Any, tok: Optional[Token]) -> None:
        """Record *tok*'s source position onto *node* if not already set."""
        if node is None or tok is None:
            return
        if isinstance(node, (list, tuple)):
            for n in node:
                self._stamp_source_position(n, tok)
            return
        if not hasattr(node, 'line'):
            return
        if not getattr(node, 'line', 0):
            try:
                node.line = tok.line
                node.col = tok.col
            except AttributeError:
                # Node types with __slots__ or read-only 'line'/'col'
                # cannot be stamped; position tracking is best-effort.
                pass
        if not getattr(node, 'source_file', ""):
            try:
                node.source_file = self.source_file
            except AttributeError:
                # Same best-effort semantics as above.
                pass

    def _parse_keyword_statement(self, value: str, label: Optional[int]
                                 ) -> Optional[ASTNode]:
        """Dispatch a keyword-prefixed statement to its parser."""
        if value == "TYPE" and self._at_type_output_stmt():
            # ``TYPE fmt, item ...`` (F2018 12.6.2) is an OUTPUT statement,
            # not a declaration — and it is indistinguishable from a
            # ``TYPE name`` declaration up to its first comma (see
            # ``_at_type_output_stmt``).  Checked BEFORE ``_TYPE_KEYWORDS``
            # below, which would claim every spelling beginning with TYPE.
            return self.parse_io()
        if value in _TYPE_KEYWORDS:
            return self.parse_declaration()
        if value in _IO_KEYWORDS:
            return self.parse_io()
        if value == "SAVE":
            # SAVE a, b, c → SAVE statement; SAVE(1, I) = expr → assignment.
            if self._looks_like_assignment_after_paren(self.pos):
                return self.parse_assignment_or_call()
            return self.parse_save()
        if value == "DATA":
            # DATA (vars, i=1,N) /vals/ → implied-DO; data(i,j) = expr → assignment.
            if self._data_after_paren_is_data():
                return self.parse_data()
            return self.parse_assignment_or_call()
        if value == "INTENT" and self._is_intent_stmt():
            return self.parse_intent_stmt()
        if value in ("CONTINUE", "CYCLE", "EXIT"):
            return self._parse_continue_like(value, label)
        # ATTRIBUTE specification statements (F2018 R826) — the statement
        # form of an attribute the typed declaration may also carry.  Listed
        # once here, by the standard's own attr-spec names, so a form the
        # parser does not model cannot be silently skipped: an unparsed
        # ``OPTIONAL :: a`` dropped the attribute (see
        # ``parse_attribute_stmt``).
        #
        # The same word can also START a different statement: ``POINTER``
        # opens the Cray pointer statement ``POINTER (p, x)``, which is not
        # an attr-spec (that form spells ``POINTER :: p``).  Take the
        # attribute reading only when it is one — otherwise the Cray pair was
        # read as an entity list and the pointee/pointer relationship was
        # lost, leaving the pointee's pointer name with no symbol at all.
        if value in _ATTRIBUTE_STMT_WORDS and self._is_attribute_stmt(value):
            return self.parse_attribute_stmt(value)
        handler = _KEYWORD_DISPATCH.get(value)
        if handler is not None:
            return getattr(self, handler)()
        # Unknown statement, skip
        self.advance()
        self.skip_to_eol()
        return None

    def _looks_like_assignment_after_paren(self, pos: int) -> bool:
        """True when ``( ... ) =`` follows at *pos* (SAVE/DATA lookahead)."""
        toks = self.tokens
        if not (pos + 2 < len(toks)
                and toks[pos + 1].kind == TokenKind.DELIMITER
                and toks[pos + 1].value == "("):
            return False
        depth = 1
        scan = pos + 2
        while depth > 0 and scan < len(toks):
            t = toks[scan]
            if t.kind == TokenKind.DELIMITER:
                if t.value == "(":
                    depth += 1
                elif t.value == ")":
                    depth -= 1
            scan += 1
        return (depth == 0 and scan < len(toks)
                and toks[scan].kind == TokenKind.OPERATOR
                and toks[scan].value == "=")

    def _data_after_paren_is_data(self) -> bool:
        """Whether this statement is a DATA statement rather than an assignment.

        The word that starts it is ambiguous: ``data`` is also a legal
        variable name, and ``data(1,1)%i = 1`` is an assignment to a
        component of an array element.  The standard settles it — a DATA
        statement is a list of ``object-list / value-list /`` pairs (R837),
        so it MUST carry the slashes, and the first top-level ``/`` comes
        before any top-level ``=``.  Looking only at the token right after
        DATA's first ``(...)`` (it had to be ``=``) missed every spelling
        whose target continues past the subscript: the assignment was parsed
        as a DATA statement and silently vanished (measured:
        gap_dg_reshape_transpose_1's ``data(1,1)%i = 1``).
        """
        toks = self.tokens
        depth = 0
        look_pos = self.pos + 1
        while look_pos < len(toks):
            t = toks[look_pos]
            if t.kind in (TokenKind.EOL, TokenKind.EOF):
                break
            if t.kind == TokenKind.DELIMITER and t.value == "(":
                depth += 1
            elif t.kind == TokenKind.DELIMITER and t.value == ")":
                depth = max(0, depth - 1)
            elif depth == 0:
                if t.kind == TokenKind.OPERATOR and t.value == "=":
                    return False          # ``data(i,j) = ...`` assignment
                if t.value == "/":
                    return True           # ``data ... /values/``
            look_pos += 1
        return True

    def _parse_continue_like(self, value: str, label: Optional[int]
                             ) -> ASTNode:
        """Parse CONTINUE / CYCLE / EXIT (optionally named)."""
        self.advance()
        if value == "CONTINUE":
            stmt = ASTNode(NodeType.CONTINUE)
        elif value == "CYCLE":
            stmt = ASTNode(NodeType.CYCLE)
        else:
            stmt = ASTNode(NodeType.EXIT)
        if label:
            stmt.label = label
        # Optional construct name: "CYCLE outer" / "EXIT outer".
        # `loop_name` is a DYNAMIC attribute: no AST dataclass declares it
        # (ast_to_hir reads it via node.get("loop_name") and step3_parse
        # serializes it out of __dict__), so it cannot be assigned through
        # the declared type.  setattr is the same idiom the I/O specifier
        # path below uses for its dynamic attributes.  The accurate fix is a
        # declared field on the CYCLE/EXIT node type — that is
        # src/ast_nodes.py, outside this change's scope.
        if value != "CONTINUE" and self.peek().kind == TokenKind.IDENTIFIER:
            setattr(stmt, "loop_name", self.advance().value)
        return stmt

    def _parse_statement_inner(self) -> Optional[ASTNode]:
        """Parse a single statement."""
        # Drain any pending declarations from multi-block COMMON
        if hasattr(self, '_pending_decls') and self._pending_decls:
            return self._pending_decls.pop(0)

        tok = self.peek()

        if tok.kind == TokenKind.EOF:
            return None

        # C preprocessor directive: carry the whole line verbatim so it can
        # be inherited into the generated C++ (the C++ compiler then performs
        # the same branch cut).  It is a statement-level marker — it can
        # appear anywhere a statement can (top-level, inside a body, even
        # between IF/ELSE branches).
        if tok.kind == TokenKind.CPP_DIRECTIVE:
            from src.ast_nodes import CppDirective
            self.advance()  # consume the directive line
            return CppDirective(text=tok.value)

        # OpenMP sentinelled directive: a statement-level marker exactly like
        # a cpp directive — it can appear anywhere a statement can, and the
        # Fortran it applies to (the structured DO for a `parallel do`) is
        # the statement that follows it.
        if tok.kind == TokenKind.OMP_DIRECTIVE:
            from src.ast_nodes import OmpDirective
            self.advance()  # consume the directive line
            return OmpDirective(payload=tok.value)

        # Handle labeled statements
        label = None
        if tok.kind == TokenKind.LABEL:
            label = int(self.advance().value)
            tok = self.peek()

        if tok.kind != TokenKind.KEYWORD and tok.kind != TokenKind.IDENTIFIER:
            # Not a statement we recognize
            return None

        value = tok.value.upper() if tok.kind == TokenKind.KEYWORD else ""

        # ``ABSTRACT INTERFACE`` (F2018 R1506): the ABSTRACT prefix does not
        # change what the block IS, so it is consumed and the same
        # ``parse_interface`` parses the body.  Unrecognised, the line was
        # taken for an identifier statement and the interface procedure's
        # dummy DECLARATIONS were parsed into the enclosing unit's own scope
        # — the interface's dummy attributes were lost, which is exactly what
        # an ABI decision keyed on the callee's declaration needs
        # (``PROCEDURE(iface) :: f`` calls: see the parser's proc_params).
        if tok.kind == TokenKind.IDENTIFIER and tok.value.upper() == "ABSTRACT" \
                and self.pos + 1 < len(self.tokens) \
                and self.tokens[self.pos + 1].kind == TokenKind.KEYWORD \
                and self.tokens[self.pos + 1].value.upper() == "INTERFACE":
            self.advance()  # ABSTRACT
            return self.parse_interface()

        # ``ENUM, BIND(C) ... END ENUM`` (F2018 R765/R766).  Neither ENUM nor
        # ENUMERATOR is a reserved word, so both arrive as IDENTIFIER tokens,
        # and an unrecognised ``end enum`` would be read as ``END <program
        # name>`` — ending the unit in the middle and leaving its remaining
        # statements to be emitted as a SECOND unit (measured: gap_dg_enum_1's
        # "Duplicate function name: MAIN__").  The block declares NAMED
        # CONSTANTS with consecutive INTEGER values, which is what the
        # declaration it produces says (F2018 7.6.3).
        #
        # The COMMA is part of the statement (R765 spells ``ENUM , BIND ( C )``)
        # and is what separates the two readings: ``enum = 1`` is an ordinary
        # assignment to a variable named ``enum`` (no reserved words), while
        # ``enum, bind(c)`` can only be the block.  Dispatching on the name
        # alone swallowed the rest of the program as enumerators and lost
        # every statement after it (measured: identifier_prefix).
        if tok.kind == TokenKind.IDENTIFIER and tok.value.upper() == "ENUM" \
                and self.pos + 1 < len(self.tokens) \
                and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER \
                and self.tokens[self.pos + 1].value == ",":
            return self._parse_enum_block()

        # Assignments: handle both IDENTIFIER and KEYWORD-as-identifier (e.g., FMT, UNIT, STAT)
        if tok.kind == TokenKind.IDENTIFIER:
            # Fixed-format Fortran is whitespace-insensitive: a run of adjacent
            # identifier tokens can spell a keyword (e.g. "C O N T I N U E" for
            # CONTINUE, "CONTINU E").  Reassemble such runs so the keyword
            # statement dispatch below sees the intended keyword.
            self._reassemble_spaced_keyword()
            tok = self.tokens[self.pos]
            value = tok.value.upper()
            if tok.kind != TokenKind.KEYWORD:
                # Fortran has no reserved words: a run of alphanumerics is ONE
                # identifier, so a leading name is parsed as an assignment/call
                # first.  A bare identifier/array/member reference is not a
                # valid statement, but it can be the fixed-format preprocessor
                # rejoining a keyword and an identifier without a space (e.g.
                # "DIMENSION" + "NUMS(2)" → DIMENSIONNUMS(2)).  Backtrace:
                # when the leading identifier has a statement-keyword prefix,
                # retry as the keyword statement — the same syntax-level
                # disambiguation gfortran performs (verified: single-line
                # INTEGERS/DIMENSIONNUMS stay names, a continued
                # DIMENSION+NUMS(2) is a DIMENSION declaration).
                saved = self.pos
                stmt = self.parse_assignment_or_call()
                if not self._is_bare_reference(stmt):
                    return stmt
                end = self.pos
                split = self._split_statement_keyword(value)
                if split is not None:
                    kw, rest = split
                    kw_stmt = self._backtrace_keyword_statement(
                        saved, kw, rest, label)
                    if kw_stmt is not None:
                        return kw_stmt
                    self.pos = end
                return stmt

        # Handle INTERFACE blocks
        if value == "INTERFACE":
            return self.parse_interface()

        if tok.kind == TokenKind.KEYWORD and value == "INTENT" \
                and self._is_intent_stmt():
            return self.parse_intent_stmt()

        if tok.kind == TokenKind.KEYWORD and value in _ATTRIBUTE_STMT_WORDS \
                and self._is_attribute_stmt(value):
            return self.parse_attribute_stmt(value)

        if tok.kind == TokenKind.KEYWORD and value not in _ASSIGNMENT_KEYWORDS:
            return self.parse_assignment_or_call()

        # Fortran allows keywords as variable names (e.g. `if = expr`).
        if self._keyword_is_assignment(value):
            return self.parse_assignment_or_call()

        # Keyword statements
        return self._parse_keyword_statement(value, label)

    @staticmethod
    def _is_bare_reference(node: Any) -> bool:
        """True when *node* is a bare identifier/array/member/substring
        reference — not an assignment, pointer assignment or call — i.e. not
        a valid statement on its own."""
        return isinstance(node, (Identifier, ArrayRef, MemberAccess,
                                 SubstringRef))

    @staticmethod
    def _split_statement_keyword(value: str) -> Optional[Tuple[str, str]]:
        """Longest keyword prefix of *value* that leaves an identifier suffix.

        Used by the bare-reference backtrace: the fixed-format preprocessor
        rejoins a continued keyword and identifier without a space, and
        Fortran (having no reserved words) leaves the keyword/name
        disambiguation to the syntax level.  Returns ``(keyword, suffix)``
        or None when *value* has no statement-keyword prefix.
        """
        upper = value.upper()
        for kw_len in range(min(len(upper), 12), 1, -1):
            kw = upper[:kw_len]
            suffix = upper[kw_len:]
            if kw in FORTRAN_KEYWORDS and suffix \
                    and (suffix[0].isalpha() or suffix[0] == '_'):
                return kw, value[kw_len:]
        return None

    def _backtrace_keyword_statement(self, saved: int, kw: str, rest: str,
                                     label: Optional[int]) -> Optional[ASTNode]:
        """Rewrite ``tokens[saved]`` from one identifier into ``KEYWORD kw``
        + ``IDENTIFIER rest`` and parse as the keyword statement.

        Returns the statement, or None (restoring the token stream and the
        parser position) when the keyword parse fails.
        """
        tok0 = self.tokens[saved]
        self.tokens[saved] = Token(
            TokenKind.KEYWORD, kw, line=tok0.line, col=tok0.col,
            source_file=tok0.source_file)
        self.tokens.insert(saved + 1, Token(
            TokenKind.IDENTIFIER, rest, line=tok0.line,
            col=tok0.col + len(kw), source_file=tok0.source_file))
        self.pos = saved
        try:
            stmt = self._parse_keyword_statement(kw, label)
        except ParseError:
            stmt = None
        if stmt is None:
            del self.tokens[saved + 1]
            self.tokens[saved] = tok0
            self.pos = saved
        return stmt

    def _keyword_is_assignment(self, value: str) -> bool:
        """True when a keyword is used as a variable name in an assignment.

        Fortran allows keywords as variable names (e.g. ``if = expr``,
        ``MODULE(3) = expr``, ``REAL(1) = expr`` with implicit typing).  Peek
        past the keyword to distinguish the keyword statement from an
        assignment that uses the keyword as an identifier.
        """
        saved = self.pos
        self.advance()  # peek past the keyword
        after_keyword = self.peek() if self.pos < len(self.tokens) else None
        self.pos = saved
        if after_keyword is None:
            return False
        if after_keyword.kind == TokenKind.OPERATOR \
                and after_keyword.value == "=":
            return True
        # DO<digits> as an assignment target: the lexer splits a fixed-form
        # "DO2" into DO + label digits ("DO150 I = ..."), but when the digits
        # are immediately followed by '=' or '(' they are the tail of a
        # variable name ("DO2 = ..." / "DO2(i) = ..."), not a DO-loop label.
        if value == "DO" and after_keyword.kind == TokenKind.INTEGER_LIT:
            after_digits = (self.tokens[saved + 2]
                            if saved + 2 < len(self.tokens) else None)
            if after_digits is not None:
                if (after_digits.kind == TokenKind.OPERATOR
                        and after_digits.value == "="):
                    return True
                if (after_digits.kind == TokenKind.DELIMITER
                        and after_digits.value == "("):
                    return True
            return False
        if after_keyword.kind != TokenKind.DELIMITER \
                or after_keyword.value != "(":
            return False
        if value in ("MODULE", "USE"):
            # MODULE(3) = expr / USE(1) = expr are array assignments: both
            # statement forms (MODULE name / USE module_name) take a unit
            # name, which can never start with an opening paren.
            return True
        if value in _TYPE_ASSIGNMENT_KEYWORDS:
            # TYPE(1) = expr / REAL(1) = expr are array assignments; TYPE(foo)
            # :: var / REAL(kind=4) :: var are declarations.  Only the former
            # has `=` after the closing paren.
            depth = 1
            scan = self.pos + 2
            while depth > 0 and scan < len(self.tokens):
                t = self.tokens[scan]
                if t.kind == TokenKind.DELIMITER:
                    if t.value == "(":
                        depth += 1
                    elif t.value == ")":
                        depth -= 1
                scan += 1
            return (scan < len(self.tokens)
                    and self.tokens[scan].kind == TokenKind.OPERATOR
                    and self.tokens[scan].value == "=")
        # Other keywords usable as variable names followed by an array
        # subscript (e.g. SELECT(j) = .false., FORMAT(3) = '(i1)') are
        # assignments only when `=` follows the closing paren.
        depth = 1
        scan = self.pos + 2
        while depth > 0 and scan < len(self.tokens):
            t = self.tokens[scan]
            if t.kind == TokenKind.DELIMITER:
                if t.value == "(":
                    depth += 1
                elif t.value == ")":
                    depth -= 1
            scan += 1
        return (scan < len(self.tokens)
                and self.tokens[scan].kind == TokenKind.OPERATOR
                and self.tokens[scan].value == "=")

    # ── Declarations ───────────────────────────────────────────

    def _normalize_double_type(self, var_type: str) -> str:
        """Fold DOUBLE-prefixed type spellings into their canonical form.

        Fortran treats whitespace inside a type keyword as insignificant:
        ``DOUBLE PRECISION`` and ``DOUBLEPRECISION`` are the same type (and
        likewise the extension ``DOUBLE COMPLEX`` / ``DOUBLECOMPLEX``).  The
        lexer emits the whitespace-free spellings as single KEYWORD tokens, so
        every spelling must be folded to the canonical 'DOUBLE PRECISION' /
        'DOUBLE COMPLEX' used by downstream passes.
        """
        if var_type == "DOUBLE":
            if self.match(TokenKind.KEYWORD, "PRECISION"):
                self.advance()
                return "DOUBLE PRECISION"
            if self.match(TokenKind.KEYWORD, "COMPLEX"):
                self.advance()
                return "DOUBLE COMPLEX"
            return "DOUBLE"
        if var_type == "DOUBLEPRECISION":
            return "DOUBLE PRECISION"
        if var_type == "DOUBLECOMPLEX":
            return "DOUBLE COMPLEX"
        return var_type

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
        from src.parser.expression_kernel import ExpressionKernel
        from src.parser.production_machine import activation_for_cursor
        from src.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxActualArgumentSequence, SyntaxChoice, SyntaxNameSyntax,
            SyntaxNode, SyntaxSequence, SyntaxTokenValue,
        )
        from src.parser.syntax_projection import project_syntax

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
            if len(length.args) == 1 and isinstance(length.args[0], Identifier):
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
        from src.parser.expression_kernel import ExpressionKernel
        from src.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxSequence, SyntaxTokenValue,
        )
        from src.parser.syntax_projection import project_syntax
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
                and isinstance(expression.args[0], Identifier)):
            return 0, expression.args[0].name, True, None
        return 0, "", False, expression

    def _parse_len_call_arg(self) -> tuple:
        """After ``LEN(``, parse the argument name up to the matching ``)``.

        Returns ``(length_name, True)``.
        """
        ident = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            ident = self.advance().value
        while not self.match(TokenKind.DELIMITER, ")") \
                and self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        return ident, True

    def _parse_kind_selector(self) -> tuple:
        """Parse a kind selector value (``8`` or ``DOUBLE``); returns ``(kind, kind_name)``.

        A literal resolves to its integer value.  A symbol resolves through the
        unit's local PARAMETER table when known; otherwise the symbol name is
        returned in ``kind_name`` so a later semantic pass can resolve it
        (e.g. a USE-imported named constant) instead of silently dropping it.
        A named symbol followed by ``(`` is a CALL-shaped constant expression
        (``KIND(1.D0)``), folded through the same authority a PARAMETER value
        is (see ``_eval_param_call``).

        KIND selector symbols are frequently lexed as KEYWORD (``DOUBLE``,
        ``LONG``, ``SHORT``, ``BYTE`` are Fortran type keywords), so both
        IDENTIFIER and KEYWORD tokens are accepted.
        """
        if self.peek().kind == TokenKind.INTEGER_LIT:
            return int(self.advance().value), "", ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            ident = self.advance().value
            if self.match(TokenKind.DELIMITER, "("):
                # ``REAL(KIND(1.D0))`` / ``REAL(KIND=KIND(1.D0))``: the
                # selector is the KIND INQUIRY applied to an expression, not
                # a named kind parameter.  F2018 R704 makes the selector a
                # constant expression, and ``scalar-int-constant-expr``
                # admits any constant inquiry — so this is the same
                # expression ``_eval_param_expr`` already folds for a
                # PARAMETER, and it is routed through it rather than folded
                # a second time here.
                return self._fold_kind_inquiry(ident)
            _pv = self._param_value(ident)
            if _pv is not None:
                return _pv, "", ""
            return 0, ident, ""
        return 0, "", ""

    def _fold_kind_inquiry(self, name: str) -> tuple:
        """Fold ``NAME(args)`` at a kind-selector position via the PARAMETER
        evaluator; the cursor is at the ``(``.

        The parenthesized group is consumed either way, so the declaration's
        own closing ``)`` is never mistaken for the group's — reading
        ``REAL(KIND(1.D0))`` as stopping at the inner ``)`` left one
        unbalanced ``)`` on the line, and every declaration spelled that way
        lost its whole variable/member list (the cursor resumed at a stray
        ``)``, so the name list parsed empty).
        """
        self.advance()  # '('
        args: List[Any] = []
        if not self.match(TokenKind.DELIMITER, ")"):
            args.append(self.parse_expression())
        # Whether the group held MORE than the one expression parsed above.
        # The skip loop below is what keeps the declaration's own ``)``
        # balanced, but the tokens it walks past are part of the selector —
        # ``len(z)+1`` parses ``z`` and leaves ``+1`` for this loop — so the
        # group is only a bare name when this loop consumed nothing.
        extra = False
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.peek().kind in (TokenKind.EOF, TokenKind.EOL):
                break
            extra = True
            self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        value = self._eval_param_call(
            FunctionCall(name=name, args=[a for a in args if a is not None]))
        if value is not None:
            return value, "", ""
        # A KIND inquiry whose argument is a NAME that could not be folded
        # here is still a KIND selector, and the name is what the semantic
        # pass must resolve — the same contract ``_parse_kind_selector``
        # states for a bare symbol (``integer(kind=wp)``).  Dropping it left
        # the declaration with NO kind selector at all, so it silently took
        # the build's default width (measured: gap_dg_associate_49's
        # ``integer(kind(z))`` inside ``associate (z => 1_8)``, where z is an
        # associate name only the HIR knows).
        #
        # Only a BARE name is recorded.  Any other unfoldable expression is
        # left empty rather than re-spelled: ``kind_name`` means "a symbol
        # whose declared kind answers this", and an arithmetic expression is
        # not one — ``len(z)+1`` is not ``len(z)``, and recording only ``z``
        # would answer the selector with a number derived from ``z`` alone
        # (measured on the same case, whose second construct spells exactly
        # that, so the declared kind came out 3 where the selector says 4).
        if not extra and len(args) == 1 and isinstance(args[0], Identifier) \
                and args[0].name:
            # WHICH inquiry it was is part of the answer: ``type(KIND(x))``
            # takes x's declared KIND, ``type(LEN(x))`` takes x's LENGTH, and
            # the two are different numbers for the same x (measured:
            # gap_dg_associate_49's ``integer(len(z))`` under -fdefault-
            # integer-8, where z's length is 4 but the default integer kind
            # is 8 — reading the length inquiry as a kind reported kind 8
            # and the program stopped on ``kind(a) .ne. 4``).
            return 0, args[0].name, name.upper()
        return 0, "", ""

    def _parse_type_kind_native(self, var_type: str) -> Any:
        """Return the unfurled type-kind selector syntax from the kernel."""
        from src.parser.expression_kernel import ExpressionKernel
        from src.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxChoice, SyntaxSequence,
        )
        if var_type.startswith("TYPE("):
            return SelectorProductionResult(
                SelectorResultKind.TYPE_KIND, SyntaxSequence(()), SyntaxAbsent())
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        from src.parser.production_machine import activation_for_cursor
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
            from src.parser.production_values import SyntaxChoice
            if type(selector) is SyntaxChoice:
                projected_selector = selector
            else:
                from src.parser.syntax_projection import project_syntax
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
        from src.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxTokenValue,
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

    def _reparse_selector(self, start: int, end: int) -> Any:
        """Re-read the token slice ``[start, end)`` as ONE expression.

        *start* and *end* bound the selector inside the type-spec's
        parentheses, both recorded before the cursor moved on.  The slice is
        parsed by a PARSER over just those tokens, so nothing after the
        selector can be consumed and the main cursor is untouched.

        ``None`` when the slice does not parse as a single expression — the
        declaration then keeps the old behaviour (no kind), rather than
        carrying a node some later reader would have to guess about.
        """
        _slice = self.tokens[start:end]
        if not _slice:
            return None
        try:
            _p = FortranParser(list(_slice), self.source_file)
            _expr = _p.parse_expression()
        except Exception:
            return None
        # The whole slice must be the expression: a trailing operator would
        # otherwise be silently dropped, which is the very loss this method
        # exists to prevent.
        _rest = [t for t in _slice[_p.pos:]
                 if t.kind not in (TokenKind.EOL, TokenKind.EOF)]
        if _rest or _expr is None:
            return None
        return _expr

    def _capture_intent_attribute(self) -> str:
        """Capture an INTENT(IN/OUT/INOUT) qualifier string."""
        intent_arg = ""
        # INTENT(IN) / INTENT(OUT) / INTENT(INOUT) — capture qualifier
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            # EVERY word inside the parentheses is part of the qualifier, and
            # they are joined without separators: ``INTENT(IN OUT)`` is the
            # same qualifier as ``INTENT(INOUT)`` (the two-word spelling the
            # reference compilers accept).  Reading only the FIRST word turned
            # an ``intent(in out)`` dummy into ``intent(in)``, and the const
            # alias that follows then made every write through it a build
            # error (gap_dg_constructor_6: "assignment of member in read-only
            # object").  A one-word spelling is unaffected.
            while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL) \
                    and not self.match(TokenKind.DELIMITER, ")"):
                _tok = self.advance()
                if _tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    intent_arg += _tok.value
            self.expect(TokenKind.DELIMITER, ")")
        return f"INTENT({intent_arg.upper()})" if intent_arg else "INTENT"

    def _capture_attribute_args(self, attr_upper: str,
                                decl: Declaration) -> None:
        """Parse attribute parenthesized args; DIMENSION bounds go to decl."""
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
                    elif self._at_assumed_rank_marker():
                        # ASSUMED-RANK dummy written as an ATTRIBUTE —
                        # ``integer, dimension(..) :: w``.  This is the
                        # same R825 dimension list ``_parse_var_dims``
                        # reads for ``integer :: w(..)``, so it must
                        # accept the same ".." marker; without it the
                        # first '.' became a bound expression, the
                        # declaration carried no rank, and the parse
                        # died on ``Expected ')'`` (gap_dg_select_rank_1).
                        self.advance()   # first '.'
                        self.advance()   # second '.'
                        dims.append([".."])
                    else:
                        dim_index = len(dims)
                        bound = self._read_dim_expr(decl, (dim_index, 0))
                        if bound is not None:
                            if self.match(TokenKind.DELIMITER, ":"):
                                self.advance()
                                upper = self._read_dim_expr(decl, (dim_index, 1))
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

    def _capture_declaration_attributes(self, decl: Declaration
                                        ) -> List[str]:
        """Capture F90 declaration attributes (INTENT/DIMENSION/ALLOCATABLE/...)."""
        # Handle F90 attributes before :: 
        captured_attrs = []
        while self.match(TokenKind.DELIMITER, ","):
            self.advance()  # consume ','
            # Capture attribute like intent(in), dimension(:), allocatable, parameter, etc.
            if self.peek().kind == TokenKind.IDENTIFIER or self.peek().kind == TokenKind.KEYWORD:
                attr_name = self.advance().value
                attr_upper = attr_name.upper()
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
                elif attr_upper == "PRIVATE":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "PUBLIC":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "VALUE":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "EXTERNAL":
                    # EXTERNAL is an attribute as well as a statement:
                    # ``LOGICAL, EXTERNAL :: SISNAN`` (slaqz1.f:142) declares
                    # the name the same way ``EXTERNAL SISNAN`` does.  Dropping
                    # it left the symbol without is_external, so a name that a
                    # module procedure elsewhere also uses was mangled to that
                    # module's symbol — the same defect as the statement form,
                    # for the `?laqz1`/`?laqz3` families.
                    captured_attrs.append(attr_upper)
                elif attr_upper in ("INTENT", "INTENTIN", "INTENTOUT", "INTENTINOUT"):
                    captured_attrs.append(self._capture_intent_attribute())
                    continue
                self._capture_attribute_args(attr_upper, decl)
        return captured_attrs

    def _propagate_decl_dimension(self, decl: Declaration) -> None:
        """Propagate declaration-level DIMENSION to per-variable dimensions."""
        # Propagate declaration-level DIMENSION to per-variable dimensions
        # (e.g., integer, dimension(3) :: num → each variable gets dims)
        if decl.dimension:
            for vi in decl.variables:
                if not vi.dimension:
                    vi.dimension = list(decl.dimension)

    def _store_parameter_values(self, decl: Declaration,
                                captured_attrs: List[str]) -> None:
        """Store PARAMETER values for later KIND resolution."""
        # Store PARAMETER values for later KIND resolution
        if "PARAMETER" in captured_attrs:
            for _vi in decl.variables:
                if _vi.initial_value is not None and isinstance(_vi.initial_value, (Literal, UnaryOp, BinaryOp, FunctionCall)):
                    _resolved = self._eval_param_expr(_vi.initial_value)
                    if _resolved is not None:
                        self._record_param_value(_vi.name, _resolved)

    def _populate_fortran_types(self, decl: Declaration, var_type: str,
                                kind: int, length: int) -> None:
        """Populate structured type info for real type declarations."""
        # Populate structured type info for real type declarations
        _meta_types = {"COMMON", "NAMELIST", "PARAMETER", "IMPLICIT", "EXTERNAL", ""}
        if var_type not in _meta_types:
            decl.fortran_type = FortranType.from_decl(
                var_type, kind, length, decl.dimension,
                deferred=decl.length_deferred,
            )
            # Also annotate each variable with the declaration-level type
            decl_base = var_type
            decl_kind = kind
            decl_len = length
            for _vi in decl.variables:
                _vi.fortran_type = FortranType.from_decl(
                    decl_base, decl_kind, _vi.char_len or decl_len, _vi.dimension,
                    deferred=decl.length_deferred,
                )

    def parse_declaration(self) -> Declaration:
        """Parse type declaration: INTEGER, REAL, DOUBLE PRECISION, TYPE(name), etc."""
        selector_slots = getattr(self, "_native_type_selector_slots", None)
        selector_slot_start = len(selector_slots) if selector_slots is not None else 0
        type_token = self.advance()
        var_type = type_token.value.upper()

        # Handle DOUBLE PRECISION / DOUBLE COMPLEX — both the two-token
        # spelling and the whitespace-free single-token spelling
        # (DOUBLEPRECISION / DOUBLECOMPLEX), which Fortran treats as
        # identical.  Canonicalize to the spaced form used downstream.
        var_type = self._normalize_double_type(var_type)

        # Handle TYPE(name) / CLASS(name) — parse the type name, reset
        # var_type.  F2018 R702: a CLASS(name) type-spec is the polymorphic
        # form of the same declared type.  The DECLARED type is normalized to
        # TYPE(t) — the entity's dynamic type is t for every shape alforce
        # lowers — but the POLYMORPHISM is not dropped: it is a property of
        # the declaration that decides which ABI the entity's dummy crosses
        # by (see ``is_polymorphic``), so it is recorded on the declaration.
        _was_class = var_type == "CLASS"
        if var_type in ("TYPE", "CLASS") \
                and self.match(TokenKind.DELIMITER, "("):
            self.advance()  # consume (
            type_name = ""
            # Fortran has no reserved words, so a derived type may be named
            # after a keyword (``type(data)``, ``type(kind)``, ...).  The
            # lexer classifies such a name as KEYWORD; accepting only
            # IDENTIFIER left ``type(data) :: y`` parsed as ``TYPE()`` with
            # ``data`` taken as the variable's name, so every ``y%c``
            # reference resolved against no struct (H008).  The companion
            # spec-scan path (``_expr_mixin`` type-spec probe) already reads
            # both kinds — one rule for "a name here", not two.
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                type_name = self.advance().value
            elif _was_class and self.peek().kind == TokenKind.OPERATOR \
                    and self.peek().value == "*":
                # CLASS(*) — the UNLIMITED POLYMORPHIC type-spec (F2018
                # R703): the ``*`` IS the type parameter, not a name.  Left
                # unconsumed, the closing ``)`` never matched, the rest of
                # the statement was read as attributes, and the declaration
                # registered NO variables at all — every reference to one of
                # them then resolved to nothing (H007).
                self.advance()  # *
                # Keep a spelling that CANNOT be mistaken for a derived type
                # with an empty name: ``TYPE()`` is what the malformed/absent
                # name path produces, and downstream must be able to tell
                # "unlimited polymorphic" (a real, if opaque, type) from it.
                var_type = "CLASS(*)"
            elif self.match(TokenKind.OPERATOR, "*"):
                # TYPE(*) — the ASSUMED-TYPE spec (F2018 R703).  The
                # declaration states that nothing is known about the actual's
                # type; it is kept as that spelling so the type mapping can
                # answer "placeholder element, the descriptor's span is the
                # authority" instead of inventing a derived-type name.
                self.advance()
                type_name = "*"
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
            if var_type != "CLASS(*)":
                var_type = f"TYPE({type_name})"

        # Handle CHARACTER*n or CHARACTER(LEN=N, KIND=N, ...)
        length = 0
        length_name = ""
        length_inquiry = False
        length_expr = None
        length_deferred = False
        length_specified = False
        if var_type == "CHARACTER":
            # Whether a LEN suffix was WRITTEN at all — asked BEFORE the
            # suffix is consumed, because ``length == 0`` afterwards cannot
            # tell ``CHARACTER(LEN=0)`` from a bare ``CHARACTER`` (whose
            # default LEN is 1, F2018 7.4.4.2).  Only a ``*`` or ``(`` right
            # after the type keyword is a length/kind selector.
            length_specified = (
                (self.peek().kind == TokenKind.OPERATOR
                 and self.peek().value == "*")
                or (self.peek().kind == TokenKind.DELIMITER
                    and self.peek().value == "("))
            (length, length_name, length_inquiry,
             length_expr, char_kind, char_kind_name) = \
                self._parse_character_length(var_type)
            if length == -2:
                # CHARACTER(LEN=:) — deferred length type parameter.  Normalize
                # to the semantic marker (length stays 0 = not yet allocated).
                length = 0
                length_deferred = True
        else:
            char_kind, char_kind_name = 0, ""

        kind, kind_name, kind_inquiry, kind_expr = self._parse_type_kind(var_type)
        if char_kind_name:
            # CHARACTER's KIND type parameter, spelled by name
            # (``CHARACTER(KIND=ISO_10646)``): it is the SAME kind-selector
            # question KindResolutionPass answers for every other intrinsic
            # type, so it is carried in the one field that question travels
            # in — a second name-carrying field would be a parallel route.
            kind_name = char_kind_name
        elif char_kind:
            kind = char_kind

        decl = Declaration(var_type=var_type, kind=kind, kind_name=kind_name,
                           kind_inquiry=kind_inquiry, kind_expr=kind_expr,
                           length=length, length_name=length_name,
                           length_inquiry=length_inquiry,
                           length_expr=length_expr,
                           length_deferred=length_deferred,
                           length_specified=length_specified,
                           is_polymorphic=_was_class)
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

        # Handle F90 attributes before ::
        captured_attrs = self._capture_declaration_attributes(decl)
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

        self._propagate_decl_dimension(decl)
        self._store_parameter_values(decl, captured_attrs)
        self._populate_fortran_types(decl, var_type, kind, length)

        return decl

    def _parse_variable_list(self, decl: Declaration,
                             common: bool = False) -> None:
        """Parse comma-separated variable list with optional dimensions.

        ``common=True`` (COMMON statements): before consuming a '/' as an
        inline DATA initializer, checks whether it begins a /blockname/
        pattern (keyword or identifier followed by '/').  If so, returns
        immediately so the caller (parse_common) can start the next COMMON
        block (audit 10.3 — single implementation).
        """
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
                # IDENTIFIER/KEYWORD/INTEGER_LIT tokens into a single name
                # (same rule as parse_assignment_or_call; matches gfortran/
                # ifort — "T SUB 0" == "TSUB0", "ALPHA S" == "ALPHAS").
                while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                    _next = self.advance()
                    _part = _next.value.lower() if _next.kind == TokenKind.KEYWORD else _next.value
                    name += _part
                vi = VariableInfo(name=name)
                dims = self._parse_var_dims(owner=vi)
                selector_slots = self._native_type_selector_slots
                selector_slot_start = len(selector_slots)
                var_len = self._parse_var_length(decl)
                dims.extend(self._parse_var_dims(owner=vi))  # dims after *len
                vi.dimension = dims
                vi.char_len = var_len
                for index in range(selector_slot_start, len(selector_slots)):
                    selector_slots[index] = replace(
                        selector_slots[index], owner=vi,
                        field_key="length_selector")
                if common:
                    if self._parse_common_var_initializer(vi, decl):
                        return  # let parse_common() start the next block
                else:
                    self._parse_var_initializer(vi)
                decl.variables.append(vi)
            else:
                break

    def _read_dim_expr(
        self, owner: ASTNode | VariableInfo | None = None,
        field_path: tuple[str | int, ...] = (),
        field_key: str = "dimension",
    ) -> Optional[Any]:
        """Parse a dimension bound expression.

        Returns an int literal, the assumed-size marker ``*``, a symbolic
        single-name string, or a parsed AST expression node (dict).  A bound
        is a full Fortran expression (F2018 8.5.8.2), so it goes through the
        Pratt expression parser — a comma inside a nested function call
        (``MAX(2*2+6,25)``) must never be mistaken for a dimension separator,
        and intrinsic calls keep their structure for the lowering stage.
        """
        tok = self.peek()
        if tok.kind in (TokenKind.EOL, TokenKind.EOF):
            return None
        if (tok.kind == TokenKind.DELIMITER
                and tok.value in (",", ")")):
            return None
        if tok.kind == TokenKind.OPERATOR and tok.value == "*":
            # assumed-size bound A(*)
            self.advance()
            return "*"
        expr = self.parse_expression()
        if expr is None:
            return None

        def bind_scalarized_expression() -> None:
            if owner is not None and field_path:
                self._bind_native_expression_slot(
                    expr, owner, field_key, field_path)

        if isinstance(expr, Literal) and expr.lit_type == "INTEGER":
            bind_scalarized_expression()
            return int(expr.value)
        if isinstance(expr, UnaryOp) and expr.op in ("-", "+") \
                and isinstance(expr.operand, Literal) \
                and expr.operand.lit_type == "INTEGER":
            # A(-1:5) — keep the plain-int fast path (existing consumers
            # expect an int for constant lower bounds).
            v = int(expr.operand.value)
            bind_scalarized_expression()
            return -v if expr.op == "-" else v
        if isinstance(expr, Identifier):
            # Single symbolic name — keep the legacy symbolic-string path
            # (resolved through global_symbols cpp_name at lowering).
            bind_scalarized_expression()
            return expr.name
        return expr

    def _bind_native_expression_slot(
        self, expression: ASTNode, owner: ASTNode | VariableInfo,
        field_key: str, field_path: tuple[str | int, ...] = (),
    ) -> None:
        slots = getattr(self, "_native_expression_slots", None)
        if not isinstance(slots, list):
            return
        for index in range(len(slots) - 1, -1, -1):
            slot = slots[index]
            if type(slot) is NativeExpressionSlot and slot.projected is expression:
                slots[index] = replace(
                    slot, owner=owner, field_key=field_key,
                    field_path=field_path)
                return

    def _at_assumed_rank_marker(self) -> bool:
        """True when the cursor is on the ``..`` of an assumed-rank dimension.

        R825: a dimension may be ``..`` (assumed rank) in the declaration of
        an assumed-rank dummy.  The lexer emits the two dots as two
        DELIMITER tokens, so the marker is a two-token lookahead.
        """
        return (self.peek().kind == TokenKind.DELIMITER
                and self.peek().value == "."
                and self.pos + 1 < len(self.tokens)
                and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER
                and self.tokens[self.pos + 1].value == ".")

    def _parse_var_dims(
        self, owner: ASTNode | VariableInfo | None = None,
        *, field_key: str = "dimension",
        field_path_prefix: tuple[str | int, ...] = (),
    ) -> list:
        """Parse ``(dim1, dim2, ...)`` after a variable or ``*len`` suffix."""
        # Each entry is one bound: an int literal, the assumed-size "*", the
        # assumed-rank "..", a symbolic name str, or a parsed expression
        # node/dict (the shape _parse_dim_bound returns and lowering consumes).
        dims: List[Any] = []
        if not self.match(TokenKind.DELIMITER, "("):
            return dims
        self.advance()
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            if self._at_assumed_rank_marker():
                # assumed-rank dimension: ``integer :: w(..)``
                self.advance()   # first '.'
                self.advance()   # second '.'
                dims.append([".."])
            elif self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                # assumed-shape dimension (no explicit lower bound)
                self.advance()
                dims.append([":"])
            elif (self.peek().kind == TokenKind.DELIMITER
                  and self.peek().value == "."
                  and self.pos + 1 < len(self.tokens)
                  and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER
                  and self.tokens[self.pos + 1].value == "."):
                # ASSUMED-RANK dummy ``a(..)`` (F2018 R825): the rank is
                # whatever the actual has, so it is not a list of bounds at
                # all.  Left to ``_read_dim_expr`` the first ``.`` was taken
                # as a bound expression and the parse stopped there, so the
                # declaration carried NO dimensions — the dummy became a
                # SCALAR, ``SIZE(a)`` answered 1, and SELECT RANK lost the
                # selector rank it exists to switch on (measured:
                # gap_dg_PR96726/7/8 and the assumed_rank family).  The
                # marker is the same ``":"`` an assumed-shape dimension
                # states, which is also what the rank-erased ABI binds.
                self.advance()   # first '.'
                self.advance()   # second '.'
                # The marker is ".." — the assumed-shape ":" whose rank is
                # NOT a compile-time fact.  Every consumer that only needs
                # the rank-erased shape treats the two alike; a consumer
                # that must know "is the rank stated here" (a SELECT RANK
                # guard, RANK(x)) can tell them apart.
                dims.append([".."])
            else:
                dim_index = len(dims)
                bound = self._read_dim_expr(
                    owner, (*field_path_prefix, dim_index, 0), field_key)
                if bound is None:
                    break
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    upper = self._read_dim_expr(
                        owner, (*field_path_prefix, dim_index, 1), field_key)
                    dims.append([bound, upper if upper is not None else ":"])
                else:
                    dims.append([bound])
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        return dims

    def _parse_var_length(self, decl: Declaration) -> int:
        """Parse an optional ``*len`` suffix on a variable; returns length."""
        var_len = decl.length
        if not self.match(TokenKind.OPERATOR, "*"):
            return var_len
        length, length_name, length_inquiry, length_expr, _, _ = \
            self._parse_character_length("CHARACTER")
        if length == -2:
            decl.length_deferred = True
            var_len = 0
        else:
            var_len = length
            if length_expr is not None:
                decl.length_expr = length_expr
            elif length_name:
                decl.length_name = length_name
                decl.length_inquiry = length_inquiry
        return var_len

    def _parse_var_initializer(self, vi: VariableInfo) -> None:
        """Parse ``/ value /`` or ``= expr`` inline initializers into *vi*."""
        if (self.match(TokenKind.DELIMITER, "/") or
                self.match(TokenKind.OPERATOR, "/")):
            # ``/ ... /`` holds a DATA-style value LIST (F2018 R532
            # data-stmt-value / data-stmt-repeat), not one value: the repeat
            # form ``r*c`` stands for r copies of c and commas separate
            # entries, so ``INTEGER L(3) /2*2,1/`` initializes L to {2,2,1}.
            # Read with the DATA statement's own value-list scanner — the ONE
            # authority for that grammar, which also consumes the opening and
            # closing ``/`` — instead of a single-token read, which took the
            # first value and left the rest of the list unparsed
            # (gap_dg_oldstyle_1: L came out as extent 3 filled 2).  A
            # one-value list keeps the plain scalar node it always had; a
            # multi-value list is exactly the array constructor ``(/ v... /)``.
            _ds = DataStmt()
            if self._parse_data_value_list(_ds, []):
                _vals = list(_ds.values)
                if len(_vals) == 1:
                    vi.initial_value = _vals[0]
                elif _vals:
                    vi.initial_value = ArrayConstructor(values=_vals)
        elif self.match(TokenKind.OPERATOR, "="):
            # F90 inline initializer: name = value (TYPE(config) :: cfg = ...)
            self.advance()
            # POINTER initialization ``name => target`` (F2018 R803 /
            # R805): the lexer does not fuse ``=>``, so the ``>`` is a
            # separate token.  Left in place it ended the variable list
            # (the loop stops at ``>``) and every LATER declarator of the
            # statement was dropped from the symbol table — ``integer,
            # pointer :: ps => null(), pa(:) => null()`` registered only
            # ``ps``, and ``pa`` resolved to nothing (H007).
            if self.match(TokenKind.OPERATOR, ">"):
                self.advance()
            val_node = self.parse_expression()
            if val_node is not None:
                vi.initial_value = val_node

    def _is_blockname_at(self, pos: int) -> bool:
        """Check if tokens at pos start a /name/ COMMON block delimiter."""
        return (pos + 2 < len(self.tokens)
                and self.tokens[pos].kind == TokenKind.OPERATOR and self.tokens[pos].value == "/"
                and self.tokens[pos + 1].kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and self.tokens[pos + 2].kind == TokenKind.OPERATOR and self.tokens[pos + 2].value == "/")

    def _parse_common_var_dims(self, dims: list) -> None:
        """Parse array dimension bounds after a variable name or *len suffix.

        Same grammar as ``_parse_var_dims``; the COMMON path accumulates into
        the caller's list so two ``name*len(d1)(d2)``-style calls append to
        one declaration (audit 10.3 — single implementation).
        """
        dims.extend(self._parse_var_dims())

    def _parse_common_var_char_len(self, decl: Declaration) -> int:
        """Parse a per-variable ``*len`` suffix; returns the char length.

        Same grammar as ``_parse_var_length`` (audit 10.3 — single
        implementation); the COMMON and regular declaration paths parse the
        identical ``*N`` / ``*(...)`` suffix.
        """
        return self._parse_var_length(decl)

    def _parse_common_var_initializer(self, vi: VariableInfo,
                                      decl: Declaration) -> bool:
        """Parse a COMMON variable inline initializer; True when a /blockname/ delimiter was hit."""
        # Before treating '/' as inline DATA init, check if it's a
        # COMMON block delimiter like /SYSTEM/.
        if self._is_blockname_at(self.pos):
            decl.variables.append(vi)
            return True  # let parse_common() start the next block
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
            if self._is_blockname_at(self.pos):
                # Oops — this wasn't inline DATA, it was a block delimiter.
                # Discard the initial_value and return.
                vi.initial_value = None
                decl.variables.append(vi)
                return True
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
            # A full expression, not just a literal — the earlier
            # `val_node` (a Literal from the DATA path) must not fix the
            # type of this rebinding.
            init_expr: Optional[ASTNode] = self.parse_expression()
            if init_expr is not None:
                vi.initial_value = init_expr
        return False

    def _parse_common_variable_list(self, decl: Declaration) -> None:
        """Parse COMMON variable list, stopping at /blockname/ delimiters."""
        self._parse_variable_list(decl, common=True)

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

    def parse_common(self) -> Optional[Declaration]:
        """Parse COMMON statement (possibly multi-block).

        Handles multi-block COMMON:
          COMMON /BLANK/ a,b /SYSTEM/ c,d   → 2 Declaration nodes

        Returns the first Declaration, or None when the statement declared
        no block at all.  Additional blocks are stored in
        self._pending_decls (list) for parse_statement to drain.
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
            value: Optional[ASTNode]
            if self.match(TokenKind.OPERATOR, "="):
                self.advance()
                value = self.parse_expression()
            else:
                value = None
            # Store numeric PARAMETER values for CHARACTER length resolution
            if isinstance(value, Literal) and value.lit_type == "INTEGER":
                try:
                    self._record_param_value(name, int(value.value))
                except (ValueError, TypeError):
                    pass
            elif value is not None:
                # Try to recursively resolve compound expressions (e.g., size=base-1)
                resolved = self._eval_param_expr(value)
                if resolved is not None:
                    self._record_param_value(name, resolved)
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
            var_type = self._normalize_double_type(type_tok.value.upper())

            # Parse optional kind: *4, *8  (mirror the *kind handling of
            # ordinary type declarations, incl. COMPLEX*N → N/2 component
            # kind).  The kind is carried into the rule VALUE so implicit
            # typing honors REAL*8 instead of silently demoting to single
            # precision (audit round 9 F2).
            kind = 0
            len_spec = None
            if self.match(TokenKind.OPERATOR, "*"):
                self.advance()
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    kind = int(self.advance().value)
                    if var_type == "COMPLEX":
                        kind = kind // 2
            elif self._implicit_type_spec_selector_ahead():
                # A declaration-type-spec may carry a PARENTHESIZED selector
                # (``CHARACTER(LEN=*,KIND=KIND('A'))``, ``REAL(KIND=8)``) and
                # the letter ranges follow it.  Without this the selector's
                # own '(' was taken for the letter-range group, so its first
                # token was read as a letter — ``ord('LEN')`` blew up with a
                # TypeError out of the parser (gap_dg_implicit_12).
                kind, len_spec = self._parse_implicit_type_spec_selector(
                    var_type, self.peek())

            self._parse_implicit_letter_ranges(rules, var_type, kind, len_spec)

            # Next rule or end
            if not self.match(TokenKind.DELIMITER, ","):
                break
            self.advance()  # consume ','

        return Declaration(var_type="IMPLICIT", implicit_rules=rules)

    def _implicit_type_spec_selector_ahead(self) -> bool:
        """Is the ``(`` group at the cursor a type-spec SELECTOR, not letters?

        ``IMPLICIT <declaration-type-spec> (letter-spec-list)`` has two
        parenthesized groups for a CHARACTER spec: ``CHARACTER(LEN=8) (Q)``.
        The grammar of the first group is a kind/char selector; the second is
        letters and ``-``.  The two are told apart by the selector's own
        tokens — an ``=`` (``LEN=``/``KIND=``), an integer literal
        (``REAL(8)``), or a nested ``(`` (``KIND(KIND('A'))``): a letter
        range cannot contain any of the three.  Reading them by shape rather
        than by the type keyword keeps ``IMPLICIT INTEGER (I-N)`` (which has
        no selector grammar at all) on the letter path.

        Scans to the matching ``)`` without moving the cursor; an unbalanced
        group is NOT a selector (the letter-range path reports it).
        """
        if not self.match(TokenKind.DELIMITER, "("):
            return False
        depth = 0
        i = self.pos
        while i < len(self.tokens):
            tok = self.tokens[i]
            if tok.kind in (TokenKind.EOL, TokenKind.EOF):
                return False
            if tok.kind == TokenKind.DELIMITER and tok.value == "(":
                depth += 1
                if depth > 1:
                    return True
            elif tok.kind == TokenKind.DELIMITER and tok.value == ")":
                depth -= 1
                if depth == 0:
                    return False
            elif tok.kind == TokenKind.OPERATOR and tok.value == "=":
                return True
            elif tok.kind == TokenKind.INTEGER_LIT:
                return True
            i += 1
        return False

    def _parse_implicit_type_spec_selector(self, var_type: str,
                                           sel_tok: Optional[Token]
                                           ) -> Tuple[int, Optional[dict]]:
        """Consume an IMPLICIT type-spec selector → ``(kind, len_spec)``.

        The rule VALUE is a ``(type, kind)`` tuple: for CHARACTER that integer
        is the LENGTH (``CHARACTER(LEN=8)`` ≡ ``CHARACTER*8``), for every
        other type the KIND (``REAL(KIND=8)`` ≡ ``REAL*8``).  The syntax is
        read by the declaration path's own helpers (``_parse_paren_length`` /
        ``_parse_type_kind``) — one grammar, not a second one here.

        A CHARACTER length the tuple cannot carry as an integer is returned as
        ``len_spec`` instead — the rule then records it as a third element:

        * a ``LEN(sym)`` inquiry (``IMPLICIT CHARACTER(LEN(ouch)) (X)``) is
          the width of *sym*, which the entity's own scope answers; and
        * any other specification expression (``LEN(x)+1``) is folded once
          those names have their declared widths.

        Both are the same two spellings a DECLARATION carries
        (``length_name`` + ``length_inquiry``, or ``length_expr``), and both
        are resolved per unit by CharLenResolutionPass — the pass that already
        owns "what is this name's CHARACTER length".  Refusing them dropped
        the whole unit instead (E012, tests/e2e_single/
        gap_dg_argument_checking_8.f90), and recording the default width
        would silently type the letters as length-1 CHARACTER — a wrong
        length that reaches codegen.  Neither is acceptable.

        A KIND selector that is not a constant, and an assumed CHARACTER
        length (``LEN=*``, carried as the ``-1`` marker exactly as a
        declaration carries it and resolved per entity), stay as they were.
        """
        if var_type == "CHARACTER":
            char_len, length_name, length_inquiry, length_expr, char_kind, \
                char_kind_name = self._parse_paren_length() or (0, "", False,
                                                                None, 0, "")
            # A length of ``*`` is LEGAL here (F2018 R865): "If the IMPLICIT
            # statement specifies a character length of *, the length is
            # determined by the entity's declaration, if any" — and a named
            # constant takes its value's length (7.4.4.2).  The ``-1``
            # assumed-length marker is therefore carried into the rule
            # exactly as a declaration carries it, and the per-entity
            # resolution happens in CharLenResolutionPass.  Refusing it here
            # dropped the whole unit, so a module whose IMPLICIT statement
            # used it vanished and every PARAMETER it declared resolved to
            # no symbol (gap_dg_implicit_12).
            len_spec = None
            if length_name or length_expr is not None:
                # A LENGTH that is not constant at parse time.  The -1
                # assumed-length marker keeps the rule's own width "not
                # stated": the entity's width comes from ``len_spec`` alone,
                # never from a width-1 placeholder.
                len_spec = {"name": length_name,
                            "inquiry": bool(length_inquiry),
                            "expr": length_expr}
                char_len = -1
            if char_kind_name or (char_kind and char_kind != KIND_CHARACTER):
                self._reject_implicit_selector(
                    "a non-default CHARACTER kind selector", sel_tok)
            return char_len, len_spec
        # Non-character type: ``(KIND=N)`` / ``(N)`` — the same suffix
        # ``_parse_type_kind`` reads on a declaration.
        kind, kind_name, _kind_inquiry, _kind_expr = self._parse_type_kind(var_type)
        if kind_name:
            self._reject_implicit_selector(
                f"a kind selector that is not a constant at parse time "
                f"(KIND={kind_name})", sel_tok)
        return kind, None

    def _reject_implicit_selector(self, reason: str,
                                  tok: Optional[Token]) -> None:
        """Report an unsupported IMPLICIT type-spec selector and stop.

        Raises ``ParseError`` so the ordinary unit-level recovery applies, and
        emits E012 first so the diagnostic survives that recovery and fails
        the file's conversion (step6_transpile) instead of leaving a
        silently-dropped unit behind.
        """
        msg = f"unsupported IMPLICIT type-spec selector: {reason}"
        if tok is not None:
            self._emit_parse_unsupported(msg, tok)
        raise ParseError(msg, tok)

    def _emit_parse_unsupported(self, message: str, token: Token) -> None:
        """Emit an E012 (unsupported syntax construct) diagnostic."""
        from src.diagnostics import Diagnostic, E_PARSE_UNSUPPORTED
        loc = self._token_location(token)
        self.diagnostics.emit(
            Diagnostic.error(E_PARSE_UNSUPPORTED, message, loc))

    def _parse_implicit_letter_ranges(self, rules: dict, var_type: str,
                                      kind: int = 0,
                                      len_spec: Optional[dict] = None) -> None:
        """Parse ``(A-Z)`` / ``(A-H, O-Z)`` letter ranges into *rules*.

        Rule values are ``(type, kind)`` tuples so implicit typing honors an
        explicit kind (``IMPLICIT REAL*8 (A-H)`` → (\"REAL\", 8)) instead of
        silently demoting to the default width (audit round 9 F2).  A kind of
        0 (the default) keeps the historical bare-type consumers working via a
        single helper (see collect_implicit_rules).

        A CHARACTER rule whose length is NOT a constant at parse time carries
        that length as a THIRD element (``len_spec``) — the same three
        spellings a declaration's markers use, resolved per unit by
        CharLenResolutionPass (see ``_parse_implicit_type_spec_selector``).

        Every token in the group must be a single LETTER: a rule key is a
        letter, and ``ord()``/``chr()`` on anything else either raised
        (``ord('LEN')`` → TypeError) or minted a nonsense key (``chr(50)`` →
        ``'2'``).  A non-letter is a diagnosed ``ParseError``.
        """
        if not self.match(TokenKind.DELIMITER, "("):
            return
        self.advance()
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            tok = self.advance()
            letter1 = tok.value.lower()
            letter2 = letter1
            if self.match(TokenKind.OPERATOR, "-"):
                self.advance()
                letter2 = self.advance().value.lower()
            if len(letter1) != 1 or not letter1.isalpha() \
                    or len(letter2) != 1 or not letter2.isalpha():
                msg = (f"IMPLICIT: expected a letter or letter range in the "
                       f"letter-spec list, got '{tok.value}'")
                self._emit_parse_error(msg, tok)
                raise ParseError(msg, tok)
            for c in range(ord(letter1), ord(letter2) + 1):
                rules[chr(c)] = ((var_type, kind) if len_spec is None
                                 else (var_type, kind, len_spec))
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()

    def parse_save(self) -> ASTNode:
        """Parse SAVE statement.
        Returns a Declaration node with is_saved flag on each variable.
        """
        from src.ast_nodes import Declaration as DeclNode
        self.advance()
        if self.match(TokenKind.EOL) or self.match(TokenKind.EOF):
            self.skip_to_eol()
            # SAVE without list means save all eligible variables
            return DeclNode(var_type="SAVE")
        # SAVE with list: save a, b, c
        # Serialized VariableInfo dicts (the parse.json shape Declaration
        # carries: "name"/"dimension"/"initial_value"/... keys).
        vars_list: List[Dict[str, Any]] = []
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
        return DeclNode(var_type="SAVE", variables=vars_list)

    def _is_attribute_stmt(self, value: str) -> bool:
        """True when the keyword statement at the cursor is an R826 attr-spec.

        ``OPTIONAL`` / ``TARGET`` / ``ALLOCATABLE`` and the rest are ordinary
        words in Fortran (no reserved words), so the keyword may equally be
        ``IF = 1``-style assignment target — the same disambiguation
        ``_keyword_is_assignment`` performs for other keywords.  A ``::`` or
        a bare name list after the keyword is the statement; ``=`` or ``(``
        immediately after it is an assignment/reference.
        """
        if self._keyword_is_assignment(value):
            return False
        if self.pos + 1 >= len(self.tokens):
            return False
        nxt = self.tokens[self.pos + 1]
        if nxt.kind == TokenKind.DELIMITER and nxt.value == ":":
            return True
        return (nxt.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and nxt.value.upper() != "(")

    def _is_intent_stmt(self) -> bool:
        """Disambiguate R849 INTENT statements from a keyword array reference."""
        if (self._keyword_is_assignment("INTENT")
                or self._looks_like_assignment_after_paren(self.pos)):
            return False
        if (self.pos + 1 >= len(self.tokens)
                or self.tokens[self.pos + 1].kind != TokenKind.DELIMITER
                or self.tokens[self.pos + 1].value != "("):
            return False
        depth = 0
        close = None
        for index in range(self.pos + 1, len(self.tokens)):
            token = self.tokens[index]
            if token.kind != TokenKind.DELIMITER:
                continue
            if token.value == "(":
                depth += 1
            elif token.value == ")":
                depth -= 1
                if depth == 0:
                    close = index
                    break
        if close is None or close + 1 >= len(self.tokens):
            return False
        following = self.tokens[close + 1]
        return (following.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                or (following.kind == TokenKind.DELIMITER
                    and following.value == ":")
                or (following.kind == TokenKind.OPERATOR
                    and following.value == "::"))

    def parse_intent_stmt(self) -> ASTNode:
        """Parse F2018 R849 ``INTENT(spec) [::] dummy-name-list``."""
        self.advance()  # INTENT
        if not self.match(TokenKind.DELIMITER, "("):
            raise ParseError("Expected '(' after INTENT")
        self.advance()
        if self.peek().kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            raise ParseError("Expected INTENT specification")
        intent_spec = self.advance().value.upper()
        if intent_spec not in {"IN", "OUT", "INOUT"}:
            raise ParseError(f"Invalid INTENT specification {intent_spec!r}")
        if not self.match(TokenKind.DELIMITER, ")"):
            raise ParseError("Expected ')' after INTENT specification")
        self.advance()
        if self.match(TokenKind.OPERATOR, "::"):
            self.advance()
        elif self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            if not self.match(TokenKind.DELIMITER, ":"):
                raise ParseError("Expected second ':' in INTENT separator")
            self.advance()

        declaration = Declaration(
            var_type="", attributes=[f"INTENT({intent_spec})"])
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            token = self.peek()
            if token.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                raise ParseError("Expected dummy argument name in INTENT statement")
            declaration.variables.append(VariableInfo(
                name=self.advance().value.lower()))
        if not declaration.variables:
            raise ParseError("INTENT statement requires a dummy argument name")
        return declaration

    def parse_attribute_stmt(self, attr: str) -> ASTNode:
        """Parse an ATTRIBUTE specification statement (F2018 R826).

        ``OPTIONAL :: a``, ``TARGET :: b``, ``ALLOCATABLE :: x`` — the
        statement form of a declaration attribute.  It declares the same
        fact the attribute in a typed declaration does (R802's attr-spec),
        so it produces the same Declaration shape: no type of its own
        (``var_type=""``, i.e. a META statement — the entity keeps whatever
        type its own declaration or the IMPLICIT rule gives it) plus the
        attribute in ``attributes``.

        Dropping the statement dropped the ATTRIBUTE: an OPTIONAL dummy
        declared this way kept ``HirParam.is_optional = False``, so the
        emitted body dereferenced a slot the caller had passed as null
        (measured: gap_dg_interface_19 emitted ``present_(a)`` for a dummy
        that has no named object, and a ``TARGET`` declared this way never
        made the entity a pointer target).
        """
        self.advance()  # the attribute keyword
        attr_upper = (attr or "").upper()
        # The ``::`` separator is OPTIONAL (R826: attr-spec [, ...] [::]
        # entity-list); consume it when the source wrote it.
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
        elif self.match(TokenKind.OPERATOR, "::"):
            self.advance()
        decl = Declaration(var_type="", attributes=[attr_upper])
        while not self.match(TokenKind.EOL) and not self.match(TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            tok = self.peek()
            if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                self.advance()
                continue
            name = self.advance().value
            vi = VariableInfo(name=name.lower())
            # An entity-decl may carry its own array shape
            # (``TARGET :: a(10)``), so read the subscript list as
            # dimensions rather than leaving it on the token stream.
            if self.match(TokenKind.DELIMITER, "("):
                vi.dimension = self._parse_pointer_dims()
            decl.variables.append(vi)
        return decl

    def parse_procedure_decl(self) -> ASTNode:
        """Parse a ``PROCEDURE(iface) [, ...] :: name[, name]...`` statement.

        F2018 R1512.  ``iface`` names an abstract interface (the INTERFACE
        block in the same unit, or a USE-imported one); the declared names
        inherit that interface's result type.  LAPACK writes this in every
        ?gees/?gges family routine::

            INTERFACE
              LOGICAL FUNCTION SELECT_PROC_TYPE(WR, WI)
                REAL WR, WI
              END FUNCTION SELECT_PROC_TYPE
            END INTERFACE
            PROCEDURE(SELECT_PROC_TYPE) :: SELECT

        The statement used to fall through to "Unknown statement, skip" —
        neither the keyword dispatch table nor _ASSIGNMENT_KEYWORDS had
        PROCEDURE — so ``SELECT`` kept no type at all and every call through
        it fell back to implicit REAL.  A LOGICAL result is returned in EAX
        while an implicit-REAL call reads XMM0, so the caller read garbage
        (sgees.f:412: BWORK came out .TRUE. for an eigenvalue SSLECT
        rejects, SDIM 3 instead of 2, 414 failures across ``sed``).

        Returns a Declaration with var_type=PROCEDURE, carrying the
        interface name so the type-resolution pass can look its result type
        up — this parser does not resolve USE-imported interfaces.
        """
        selector_slots = getattr(self, "_native_type_selector_slots", None)
        selector_slot_start = len(selector_slots) if selector_slots is not None else 0
        self.advance()  # PROCEDURE
        iface_name = ""
        decl_extra_attrs: List[str] = []
        decl_kind = 0
        decl_length = 0
        decl_length_expr = None
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
            self.advance()  # (
            if self.peek().kind == TokenKind.KEYWORD \
                    and str(self.peek().value or "").upper() \
                    in _PROC_TYPE_SPEC_KEYWORDS:
                # R1502's other form: the parentheses hold a
                # ``declaration-type-spec`` (``PROCEDURE(INTEGER)``,
                # ``PROCEDURE(CHARACTER(LEN=5))``, ``PROCEDURE(REAL(8))``),
                # which states an IMPLICIT interface whose RESULT is that
                # type.  Reading it as an interface NAME matched nothing, so
                # the entity's result type was unknown and a
                # ``procedure(character(len=5)), pointer`` was called through
                # an ``fstring<1>`` cast (gap_dg_proc_ptr_23).
                _spec = self.parse_declaration()
                decl_kind = _spec.kind
                decl_length = _spec.length
                decl_length_expr = _spec.length_expr
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == ")":
                    self.advance()  # )
                decl_extra_attrs.append(
                    f"PROCEDURE_TYPE({_spec.var_type.upper()})")
            else:
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    iface_name = self.advance().value
                while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF) \
                        and self.peek().value != ")":
                    self.advance()
                if self.peek().value == ")":
                    self.advance()  # )
        decl = Declaration(var_type="PROCEDURE", kind=decl_kind,
                           length=decl_length, length_expr=decl_length_expr,
                           attributes=[f"PROCEDURE({iface_name})"]
                           + decl_extra_attrs)
        if selector_slots is not None:
            for index in range(selector_slot_start, len(selector_slots)):
                selector_slots[index] = replace(
                    selector_slots[index], owner=decl)
        # proc-decl-attr-spec-list (F2018 R1514: POINTER / INTENT / OPTIONAL /
        # SAVE / ...) sits between the interface name and the ``::``.  It is
        # an attribute list, not a name list: reading it as names registered
        # ``pointer`` / ``intent`` / ``in`` as declared variables of the unit
        # (``PROCEDURE(),POINTER,INTENT(IN) :: p``), which then shadowed
        # same-named entities and left the real declarator untouched by any
        # attribute.  Consume it into ``attributes`` exactly like the
        # component form below does.  The set is CLOSED
        # (``_PROC_DECL_ATTR_WORDS``, R1514), which is what tells an
        # attribute from the first declarator when the ``::`` is absent — a
        # spelling gfortran accepts.
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == ":":
                break
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if str(tok.value).upper() not in _PROC_DECL_ATTR_WORDS:
                    break          # the declarator list starts here
                decl.attributes.append(str(tok.value).upper())
                self.advance()
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == "(":
                    depth = 0
                    while self.peek().kind not in (TokenKind.EOL,
                                                   TokenKind.EOF):
                        if self.peek().kind == TokenKind.DELIMITER:
                            if self.peek().value == "(":
                                depth += 1
                            elif self.peek().value == ")":
                                depth -= 1
                                if depth == 0:
                                    self.advance()
                                    break
                        self.advance()
                continue
            self.advance()  # ','
        self._skip_type_colons()
        # The declarator list is the ordinary one (R1512 entity-decl): each
        # name may carry ``=> null-init`` (a procedure pointer's initial
        # association, F2018 R805).  Reading the line token by token instead
        # registered the INITIALIZER's procedure name (``null``) as a second
        # declarator and dropped the initializer entirely.
        self._parse_variable_list(decl)
        return decl

    def parse_procedure_component_decl(self) -> Declaration:
        """Parse a TYPE block's ``PROCEDURE(iface), attrs :: name => init``.

        F2018 R741 ``proc-component-def-stmt``.  A procedure-pointer
        component — test-drive's ``type(testsuite_type)`` carries
        ``procedure(collect_interface), pointer, nopass :: collect =>
        null()`` and dispatches every test suite through it.

        Distinct from ``parse_procedure_decl`` (R1512), which declares local
        procedure pointers and has no component attribute list: feeding the
        component form through it registered ``pointer`` / ``nopass`` as
        variable names.  The interface name is carried in the returned
        Declaration's ``var_type`` — a ``TypeMember`` has no attribute list
        to hold it (``_append_type_members`` copies only ``var_type``).

        ``=> null()`` is kept as ``initial_value`` so the member mapping can
        emit the C++ null pointer; any other initialization target is
        parsed and carried the same way but is not modelled by the mapping.
        """
        self.advance()  # PROCEDURE
        iface_name = ""
        decl_type_spec = ""
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
            self.advance()  # (
            if self.peek().kind == TokenKind.KEYWORD \
                    and str(self.peek().value or "").upper() \
                    in _PROC_TYPE_SPEC_KEYWORDS:
                # ``declaration-type-spec`` form (R1502), as in the
                # non-component statement — the component's RESULT type.
                _spec = self.parse_declaration()
                decl_type_spec = _spec.var_type
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == ")":
                    self.advance()  # )
            else:
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    iface_name = self.advance().value
                while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF) \
                        and self.peek().value != ")":
                    self.advance()
                if self.peek().value == ")":
                    self.advance()  # )
        # proc-component-attr-spec-list (R742: access-spec | NOPASS | PASS |
        # POINTER) up to the ``::``.  NOPASS is the one spec that changes what
        # a CALL through the component MEANS: without it the interface's first
        # dummy is the passed-object dummy (F2018 R741 + 7.5.1.1), so the
        # object is passed as the call's first actual argument.  Dropping the
        # spec made every component call pass only its written actuals, so the
        # object went missing and every argument shifted one slot left
        # (016-json-fortran: ``call json%parse_value(unit=..., str=...,
        # value=p)`` reached ``parse_value_recursive`` with ``&iunit`` where
        # its ``class(json_core)`` dummy belonged).  The spec is recorded in
        # the Declaration's attribute list, the shape ``_append_type_members``
        # already reads ALLOCATABLE from.
        nopass = False
        pass_arg = ""
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.peek().kind == TokenKind.DELIMITER \
                    and self.peek().value == ":":
                break
            _attr = str(self.peek().value or "").upper()
            if _attr == "NOPASS":
                nopass = True
            elif _attr == "PASS":
                # ``PASS(x)`` (R742): x is the interface dummy that receives
                # the object.  Recorded, not assumed to be the first —
                # ``PASS(x)`` on ``subroutine obp(w, x)`` passes the object
                # SECOND (gap_dg_proc_ptr_comp_pass_3).
                self.advance()
                if self.peek().kind == TokenKind.DELIMITER \
                        and self.peek().value == "(":
                    self.advance()
                    if self.peek().kind in (TokenKind.IDENTIFIER,
                                            TokenKind.KEYWORD):
                        pass_arg = str(self.advance().value).lower()
                    while self.peek().kind not in (TokenKind.EOL,
                                                   TokenKind.EOF) \
                            and self.peek().value != ")":
                        self.advance()
                    if self.peek().value == ")":
                        self.advance()
                continue
            self.advance()
        self._skip_type_colons()

        decl = Declaration(
            var_type=f"PROCEDURE({decl_type_spec or iface_name})")
        if nopass:
            decl.attributes.append("NOPASS")
        if pass_arg:
            decl.attributes.append(f"PASS({pass_arg})")
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == ",":
                self.advance()
                continue
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                var = VariableInfo(name=self.advance().value.lower())
                # component-initialization: ``=> null-init`` (``=`` ``>``
                # are two tokens — the lexer does not fuse ``=>``).
                if self.match(TokenKind.OPERATOR, "=") \
                        and self.pos + 1 < len(self.tokens) \
                        and self.tokens[self.pos + 1].kind == TokenKind.OPERATOR \
                        and self.tokens[self.pos + 1].value == ">":
                    self.advance()  # =
                    self.advance()  # >
                    var.initial_value = self.parse_expression()
                decl.variables.append(var)
                continue
            self.advance()  # skip unexpected tokens
        return decl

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
        """Parse INTRINSIC statement.

        F2018 10.1.6.3: the statement makes the named procedures INTRINSIC
        within the scoping unit, which outranks a generic interface of the
        same name (10.1.6.2 p3 — a generic binding is what a name means when
        it is not declared INTRINSIC).  The names are therefore a
        DECLARATION-level fact and must reach the symbol table; discarding
        the statement left ``intrinsic ichar`` in a module that also declares
        ``interface ichar`` unresolvable (gap_dg_whole_file_35).
        """
        self.advance()  # INTRINSIC
        decl = Declaration(var_type="INTRINSIC")
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            tok = self.peek()
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name_tok = self.advance()
                name = name_tok.value.lower() if name_tok.kind == TokenKind.KEYWORD else name_tok.value
                decl.variables.append(VariableInfo(name=name))
            else:
                self.advance()  # skip unexpected tokens
        return decl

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
                entry = self._parse_equiv_var()
                if entry is None:
                    break
                group_vars.append(entry)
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

    def _parse_equiv_var(self) -> Optional[dict]:
        """Parse one EQUIVALENCE variable; returns entry dict or None."""
        tok = self.peek()
        if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return None
        self.advance()
        vname = tok.value
        # Heterogeneous entry: "indices" is a list (of tokens or of index
        # dicts) while "substr_start"/"substr_end" are index-expression
        # dicts, so the value type is Any, not a single Sequence.
        entry: Dict[str, Any] = {"name": vname, "indices": []}
        indices: List[Any] = entry["indices"]
        substr_start = None
        substr_end = None
        # Check for array indices: name(idx1, idx2, ...) or substring name(lo:hi)
        if self.match(TokenKind.DELIMITER, "("):
            idx_tokens = self._parse_balanced_tokens()
            has_colon = any(
                t.kind == TokenKind.DELIMITER and t.value == ":"
                for t in idx_tokens)
            if has_colon:
                substr_start, substr_end = _resolve_substring_bounds(idx_tokens)
            else:
                indices = _indices_from_tokens(idx_tokens)
                # After array indices like s1(1), a following substring (1:1).
                if self.match(TokenKind.DELIMITER, "("):
                    sub_tokens = self._parse_simple_paren_tokens()
                    if any(t.kind == TokenKind.DELIMITER and t.value == ":"
                           for t in sub_tokens):
                        substr_start, substr_end = \
                            _resolve_substring_bounds(sub_tokens)
        entry["indices"] = indices
        if substr_start is not None:
            entry["substr_start"] = substr_start
            entry["substr_end"] = substr_end
        return entry

    def _parse_balanced_tokens(self) -> list:
        """Consume ``(...)`` content as a balanced token list."""
        self.advance()  # consume '('
        depth = 1
        tokens = []
        while depth > 0 and not self.match(TokenKind.EOF):
            t = self.peek()
            if t.kind == TokenKind.DELIMITER and t.value == "(":
                depth += 1
                tokens.append(t)
                self.advance()
            elif t.kind == TokenKind.DELIMITER and t.value == ")":
                depth -= 1
                if depth > 0:
                    tokens.append(t)
                self.advance()
            elif t.kind == TokenKind.EOL:
                break
            else:
                tokens.append(t)
                self.advance()
        return tokens

    def _parse_simple_paren_tokens(self) -> list:
        """Consume tokens until the first ``)`` (non-balanced)."""
        self.advance()  # consume '('
        tokens = []
        while not self.match(TokenKind.DELIMITER, ")") \
                and not self.match(TokenKind.EOF) \
                and not self.match(TokenKind.EOL):
            tokens.append(self.advance())
        self.expect(TokenKind.DELIMITER, ")")
        return tokens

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
                dims = self._parse_pointer_dims()
            self.expect(TokenKind.DELIMITER, ")")  # consumes outer )
            pairs.append({
                "pointer": ptr_name,
                "pointee": pointee_name,
                "dims": dims,
            })
        self.skip_to_eol()
        return {"__type__": "PointerStmt", "pairs": pairs}

    def _parse_pointer_dims(self) -> list:
        """Parse a pointee's ``(dim1, dim2, ...)`` dimension list."""
        # One bound is an int literal or a symbolic name str (a bare ":"
        # marks an unbounded one) — the raw parse.json dimension shape.
        dims: List[List[Any]] = []
        lower: Any
        upper: Any
        self.advance()  # consume (
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            if self.peek().kind == TokenKind.OPERATOR \
                    and self.peek().value == "*":
                self.advance()
                dims.append(["*"])
            elif self.peek().kind == TokenKind.IDENTIFIER:
                lower = self.advance().value
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    if self.match(TokenKind.DELIMITER, ",") \
                            or self.match(TokenKind.DELIMITER, ")"):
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
                    upper = self.advance().value \
                        if self.peek().kind == TokenKind.INTEGER_LIT else None
                    dims.append([lower, upper])
                else:
                    dims.append([lower])
            elif self.peek().kind == TokenKind.DELIMITER \
                    and self.peek().value == ":":
                self.advance()
                dims.append([":"])
            else:
                break
        self.expect(TokenKind.DELIMITER, ")")  # consumes inner )
        return dims

    def parse_entry(self) -> ASTNode:
        """Parse ENTRY statement with optional parameters and alternate returns."""
        self.advance()  # consume ENTRY keyword
        name = ""
        # Rebound from _parse_entry_params; the same {type, name} dict shape
        # as the SUBROUTINE parameter list.
        params: List[Dict[str, Any]] = []
        alt_returns = 0
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self._read_spaced_name()
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
            self.advance()  # consume (
            params, alt_returns = self._parse_entry_params(")")
            if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ")":
                self.advance()
        # ``ENTRY name(...) RESULT(result_name)`` — the entry's result
        # variable, exactly as a FUNCTION's RESULT clause (F2018 R1535).
        # Dropping it left the entry assigning to that variable while its
        # C++ return slot stayed uninitialized (gap_dg_entry_14's m2/m3:
        # ``entry ent(a) result(func2)`` returned garbage).
        result_name = ""
        if self.match(TokenKind.KEYWORD, "RESULT"):
            self.advance()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    result_name = self.advance().value
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
        self.skip_to_eol()
        entry = Subroutine(
            name=name,
            params=params,
            alternate_returns=alt_returns,
            is_entry=True,
            result_name=result_name,
        )
        return entry

    def _parse_entry_params(self, closing_delim: str) -> Tuple[list, int]:
        """Parse parameter list with alternate return * markers.
        Returns (params_list, alt_return_count)."""
        params: List[Dict[str, Any]] = []
        alt_returns = 0
        while self.peek().kind != TokenKind.EOF and self.peek().value != closing_delim:
            if self.peek().value == "*" and self.peek().kind == TokenKind.OPERATOR:
                alt_returns += 1
                params.append({"type": "alt_return", "name": ""})
                self.advance()
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                params.append({"type": "param", "name": self._read_spaced_name()})
            elif self.peek().value == ",":
                self.advance()
            else:
                self.advance()
        return params, alt_returns

    # ── DATA ───────────────────────────────────────────────────

    def _append_data_value(self, ds: DataStmt, val: Any, repeat_count: int,
                           repeat_count_param: Optional[str]) -> None:
        """Append a DATA value, expanding a repeat count or recording a PARAMETER count."""
        if repeat_count_param:
            ds.values.append({"__type__": "DataRepeatCount",
                              "count_name": repeat_count_param, "value": val})
        else:
            for _ in range(repeat_count):
                ds.values.append(val)

    def _parse_data_repeat_count(self) -> Tuple[int, Optional[str]]:
        """Parse a DATA repeat-count prefix ``n*`` or ``param*``.

        Returns ``(repeat_count, repeat_count_param)``: the integer count
        (1 when absent) and the PARAMETER name when the count is a
        PARAMETER reference.
        """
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
        return repeat_count, repeat_count_param

    def _parse_complex_parts(self) -> Optional[Tuple[Any, Any, bool]]:
        """Parse ``(real, imag)`` complex-literal parts after ``(`` is consumed.

        Returns ``(re_val, im_val, is_double)`` or None when the parenthesized
        group is not a complex literal (caller skips the paren block).

        A NUMERIC part is returned as the ``Literal`` node the lexer produced,
        not as its text: the node carries the literal's KIND (``0.7D0`` is
        DOUBLE_LIT, ``0.7E0`` is REAL_LIT), and every consumer needs it.  A
        SIGN in front of a literal node is applied to that node's ``value``,
        keeping its ``lit_type`` — the kind survives the sign.

        Returning bare text lost the kind at exactly this point: a
        COMPLEX(8) DATA initializer written ``(0.7D0,-0.8D0)`` was classified
        DOUBLE_COMPLEX correctly, but each component then reached lowering as
        the string ``"0.7E0"`` — re-read as a DEFAULT REAL — so the
        constructor took a single-precision literal
        (``f2c_c16(0.7E0f, -0.8E0f)``) and the value was rounded to float
        before being widened.  Measured on LAPACK's zblat1, whose CX1/CY1/CT8
        DATA decks use ``D0``: 229 numerical errors in the suite summary.
        """
        re_val, im_val = None, None
        re_sign = ""
        re_is_double = False
        if self.match(TokenKind.OPERATOR, "+") or self.match(TokenKind.OPERATOR, "-"):
            re_sign = self.advance().value
        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                 TokenKind.DOUBLE_LIT):
            re_is_double = (self.peek().kind == TokenKind.DOUBLE_LIT)
            re_lit = self.parse_literal()
            re_val = self._signed_literal(re_lit, re_sign)
        elif self.peek().kind == TokenKind.IDENTIFIER:
            re_val = self.advance().value
        if re_val is None or not self.match(TokenKind.DELIMITER, ","):
            return None
        self.advance()  # consume ,
        im_sign = ""
        im_is_double = False
        if self.match(TokenKind.OPERATOR, "+") or self.match(TokenKind.OPERATOR, "-"):
            im_sign = self.advance().value
        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                 TokenKind.DOUBLE_LIT):
            im_is_double = (self.peek().kind == TokenKind.DOUBLE_LIT)
            im_lit = self.parse_literal()
            im_val = self._signed_literal(im_lit, im_sign)
        elif self.peek().kind == TokenKind.IDENTIFIER:
            im_val = self.advance().value
        if im_val is None or not self.match(TokenKind.DELIMITER, ")"):
            return None
        self.advance()  # consume )
        return re_val, im_val, (re_is_double or im_is_double)

    @staticmethod
    def _negated_part(part: Any) -> Any:
        """Negate one complex-literal part, preserving what it is.

        A part is either a NAME (a bare string, a PARAMETER reference whose
        sign is part of its text) or a literal NODE.  Both are handled here so
        the caller never has to pattern-match: the node keeps its ``lit_type``
        and ``kind``, and only ``value`` flips.
        """
        if isinstance(part, str):
            if part.startswith("-"):
                return part[1:]
            if part.startswith("+"):
                return "-" + part[1:]
            return "-" + part
        v = getattr(part, 'value', None)
        if isinstance(v, str):
            part.value = v[1:] if v[:1] in "+-" else v
            part.value = "-" + part.value
        elif isinstance(v, (int, float)):
            part.value = -v
        return part

    @staticmethod
    def _signed_literal(lit: Any, sign: str) -> Any:
        """Apply *sign* to a literal node's VALUE, keeping its kind fields.

        The sign belongs to the expression, the KIND belongs to the literal
        (F2018 7.4.4.2), so they are carried on the same node rather than
        folded into its text — which is what dropped the kind.
        """
        if not sign:
            return lit
        v = getattr(lit, 'value', None)
        if isinstance(v, str):
            # A text value may already be signed (``-0.7E0`` from the lexer).
            lit.value = v[1:] if v[:1] in "+-" else v
            if sign == "-":
                lit.value = "-" + lit.value
        elif isinstance(v, (int, float)):
            lit.value = -v if sign == "-" else v
        else:
            return lit
        return lit

    def _parse_negated_data_value(self, ds: DataStmt, repeat_count: int,
                                  repeat_count_param: Optional[str]) -> None:
        """Parse a negated value in a DATA list: ``-0.49`` or ``-(1, -2)``."""
        # Negative number: -0.49 or -(1, -2) → negate literal/complex value
        self.advance()
        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                 TokenKind.DOUBLE_LIT):
            lit = self.parse_literal()
            if isinstance(lit.value, str):
                lit.value = "-" + lit.value
            else:
                lit.value = -lit.value
            self._append_data_value(ds, lit, repeat_count, repeat_count_param)
        elif self.match(TokenKind.DELIMITER, "("):
            # -(real, imag): negated complex literal in DATA
            self.advance()  # consume (
            parts = self._parse_complex_parts()
            if parts is None:
                self._skip_paren_block()
                return
            re_val, im_val, is_double = parts
            # Negate both real and imaginary parts.  Each part may be a
            # literal NODE (which keeps its own kind) or a bare name (a
            # PARAMETER reference), so the sign is applied through the same
            # helper the parts themselves were built with — pattern-matching
            # on ``str`` alone crashed with "bad operand type for unary -".
            re_val = self._negated_part(re_val)
            im_val = self._negated_part(im_val)
            lit_type = "DOUBLE_COMPLEX" if is_double else "COMPLEX"
            for _ in range(repeat_count):
                ds.values.append(Literal(
                    value=(re_val, im_val),
                    lit_type=lit_type
                ))

    def _parse_complex_data_value(self, ds: DataStmt, repeat_count: int,
                                  repeat_count_param: Optional[str]) -> None:
        """Parse a ``(real, imag)`` complex literal in a DATA list."""
        # Complex literal: (real, imag) in DATA statement
        # real/imag may be numeric literals or identifiers (PARAMETER refs)
        self.advance()  # consume (
        parts = self._parse_complex_parts()
        if parts is None:
            # If we get here it wasn't a complex literal — skip rest of (..)
            self._skip_paren_block()
            return
        re_val, im_val, is_double = parts
        lit_type = "DOUBLE_COMPLEX" if is_double else "COMPLEX"
        for _ in range(repeat_count):
            ds.values.append(Literal(
                value=(re_val, im_val),
                lit_type=lit_type
            ))

    def _parse_data_value_list(self, ds: DataStmt, targets: list) -> bool:
        """Parse a DATA value list /v1, v2, .../ into ds; True if matched."""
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
                repeat_count, repeat_count_param = self._parse_data_repeat_count()
                if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                         TokenKind.STRING_LIT, TokenKind.DOUBLE_LIT,
                                         TokenKind.HEX_LIT, TokenKind.OCTAL_LIT,
                                         TokenKind.BINARY_LIT):
                    val_node = self.parse_literal()
                    self._append_data_value(ds, val_node, repeat_count,
                                            repeat_count_param)
                elif self.peek().kind == TokenKind.HOLLERITH:
                    h_val = self.advance().value
                    self._append_data_value(ds, Literal(value=h_val, lit_type="HOLLERITH"),
                                            repeat_count, repeat_count_param)
                elif self.match(TokenKind.OPERATOR, "-"):
                    self._parse_negated_data_value(ds, repeat_count, repeat_count_param)
                elif (self.peek().kind == TokenKind.OPERATOR
                      and self.peek().value.upper().startswith(
                          (".TRUE.", ".FALSE.", ".T.", ".F."))):
                    # Logical constant in DATA statement: .true. / .false.
                    tok = self.advance()
                    val = 1 if tok.value.upper().startswith((".TRUE.", ".T.")) else 0
                    self._append_data_value(ds, Literal(value=val, lit_type="LOGICAL"),
                                            repeat_count, repeat_count_param)
                elif self.match(TokenKind.DELIMITER, "("):
                    self._parse_complex_data_value(ds, repeat_count, repeat_count_param)
                elif self.peek().kind == TokenKind.IDENTIFIER:
                    # A value is a NAMED CONSTANT or a STRUCTURE CONSTRUCTOR
                    # (F2018 8.5.9) — ``data x / t(1, 2) /``.  The
                    # parenthesised form must be parsed as the constructor it
                    # is: reading only the name dropped the arguments
                    # entirely, so the statement carried a bare Identifier
                    # (no expression, nothing to type) and the component's
                    # declared value was lost (gap_dg_pr59910,
                    # gap_dg_array_constructor_32).
                    if (self._peek_next_kind() == TokenKind.DELIMITER
                            and self._peek_next_value() == "("):
                        self._append_data_value(ds, self.parse_primary(),
                                                repeat_count,
                                                repeat_count_param)
                        continue
                    id_val = self.advance().value
                    self._append_data_value(ds, {"__type__": "Identifier", "name": id_val},
                                            repeat_count, repeat_count_param)
                else:
                    self.advance()  # skip unrecognized
            return True
        return False

    def parse_data(self) -> DataStmt:
        """Parse DATA statement."""
        self.advance()  # DATA
        ds = DataStmt()
        # Parse: DATA nlist/clist/ ...
        # nlist is a list of variable names (or implied-DO)
        # clist is a list of values enclosed in //
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            targets = self._parse_data_targets()
            if targets:
                ds.targets.extend(targets)
                ds.target_groups.append(len(targets))
            # Parse value list: /val1, val2, .../
            if self._parse_data_value_list(ds, targets):
                continue
            # If not /, move on
            if self.peek().kind in (TokenKind.DELIMITER, TokenKind.EOL, TokenKind.EOF):
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                break
            self.advance()
        return ds

    def _parse_data_targets(self) -> list:
        """Parse one DATA target list (identifiers, array refs, implied-DO)."""
        # A target is an ImpliedDo node, an Identifier/ArrayRef node, or a
        # serialized index dict — heterogeneous by construction.
        targets: List[Any] = []
        while True:
            if self.match(TokenKind.DELIMITER, "("):
                # Try implied-DO: (numsi(i), i=1,2)
                ido = self._try_parse_implied_do()
                if ido is not None:
                    targets.append(ido)
                else:
                    break  # not an implied-DO, skip the (
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name = self.advance().value
                if self.match(TokenKind.DELIMITER, "%"):
                    # A DATA target is a DESIGNATOR (F2018 R765), so a
                    # component of a structure is one too: ``data a%p / i /``
                    # associates the pointer component.  The chain is the
                    # expression parser's own (one rule for both); the
                    # optional ``(lo:hi)`` window of a CHARACTER component is
                    # the same suffix an array-element target carries.
                    node = self._parse_member_chain(name, "%")
                    if self.match(TokenKind.DELIMITER, "("):
                        node = self._parse_data_substring_suffix(node)
                    targets.append(node)
                elif self.match(TokenKind.DELIMITER, "("):
                    targets.append(self._parse_data_array_ref(name))
                else:
                    targets.append(Identifier(name=name))
            else:
                break
            # Comma between targets: DATA a, b, c /...
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                # Peek ahead: if next is /, end of target list.
                if (self.match(TokenKind.DELIMITER, "/")
                        or self.match(TokenKind.OPERATOR, "/")):
                    self.pos -= 1  # un-consume /
                    break
            else:
                break
        return targets

    def _parse_data_array_ref(self, name: str) -> dict:
        """Parse ``name(idx...)`` DATA target (with optional substring suffix)."""
        self.advance()  # consume (
        # An index is a Literal, an Identifier dict, or a [lo, hi] range of
        # either (with None for an open bound) — heterogeneous.
        indices: List[Any] = []
        while True:
            # An OPEN-bounded range (``b(:)``, ``b(:5)``): the section's
            # extent is the DECLARATION's, so the bound is recorded as absent
            # and resolved where the declaration is known.  Without this the
            # subscript list ended at the ':' and the rest of the DATA line
            # (its values included) was dropped.
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()  # ':'
                hi_open: Any = None
                if self.peek().kind in (TokenKind.INTEGER_LIT,
                                        TokenKind.REAL_LIT,
                                        TokenKind.DOUBLE_LIT):
                    hi_open = self.parse_literal()
                elif self.peek().kind == TokenKind.IDENTIFIER:
                    hi_open = {"__type__": "Identifier",
                               "name": self.advance().value}
                indices.append([None, hi_open])
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                    break
                break
            if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                    TokenKind.DOUBLE_LIT):
                val = self.parse_literal()
                # Colon range: lo:hi
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    if self.peek().kind in (TokenKind.INTEGER_LIT,
                                            TokenKind.REAL_LIT,
                                            TokenKind.DOUBLE_LIT):
                        indices.append([val, self.parse_literal()])
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        indices.append([val, {"__type__": "Identifier",
                                              "name": self.advance().value}])
                    else:
                        indices.append([val, None])
                else:
                    indices.append(val)
            elif self.peek().kind == TokenKind.IDENTIFIER:
                id_name = self.advance().value
                # Colon range: id_lo:id_hi
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    id_node = {"__type__": "Identifier", "name": id_name}
                    if self.peek().kind in (TokenKind.INTEGER_LIT,
                                            TokenKind.REAL_LIT,
                                            TokenKind.DOUBLE_LIT):
                        indices.append([id_node, self.parse_literal()])
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        indices.append([id_node, {"__type__": "Identifier",
                                                  "name": self.advance().value}])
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
        arr_ref = {"__type__": "ArrayRef", "name": name, "indices": indices}
        return self._parse_data_substring_suffix(arr_ref)

    def _parse_data_substring_suffix(self, arr_ref: Any) -> Any:
        """Parse an optional ``(lo:hi)`` substring suffix after a DATA target.

        The target may be an array ref or any other designator dict (a
        member-access chain); the window is attached to it unchanged.
        """
        if not self.match(TokenKind.DELIMITER, "("):
            return arr_ref
        saved_pos = self.pos
        self.advance()  # consume (
        if (self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER)
                and self.pos + 1 < len(self.tokens)
                and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER
                and self.tokens[self.pos + 1].value == ":"):
            lo = self.parse_literal()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
                if self.peek().kind in (TokenKind.INTEGER_LIT,
                                        TokenKind.IDENTIFIER):
                    hi = self.parse_literal() \
                        if self.peek().kind == TokenKind.INTEGER_LIT \
                        else {"__type__": "Identifier",
                              "name": self.advance().value}
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                        return {"__type__": "SubstringRef",
                                "target": arr_ref,
                                "start": lo,
                                "end": hi}
        self.pos = saved_pos
        return arr_ref

    # ── Assignments and CALL ───────────────────────────────────

    def parse_assignment_or_call(self) -> ASTNode:
        """Parse an assignment or CALL statement."""
        name = self._merge_ident_name()  # variable or function name
        target = None

        if self.match(TokenKind.DELIMITER, "%"):
            target = self._parse_member_chain(name, "%")
        elif self.match(TokenKind.DELIMITER, "."):
            target = self._parse_member_chain(name, ".")
        else:
            target = Identifier(name=name)

        if self.match(TokenKind.DELIMITER, "("):
            return self._parse_indexed_target(name, target)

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

    def _merge_ident_name(self) -> str:
        """Merge consecutive IDENTIFIER/KEYWORD/INTEGER_LIT tokens (Fortran spaces)."""
        name = self.advance().value
        while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                                   TokenKind.INTEGER_LIT):
            _next = self.advance()
            _part = _next.value.lower() \
                if _next.kind == TokenKind.KEYWORD else _next.value
            name += _part
        return name

    def _parse_member_chain(self, name: str, delim: str) -> ASTNode:
        """Parse ``name<delim>member[...]`` member-access chain (F90 ``%`` / DEC ``.``)."""
        self.advance()  # consume the first delim
        member = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            member = self.advance().value
        cur = MemberAccess(target=Identifier(name=name), member=member.lower())
        while self.match(TokenKind.DELIMITER, delim):
            self.advance()
            m = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                m = self.advance().value
            cur = MemberAccess(target=cur, member=m.lower())
        return cur

    def _make_member_array_ref(self, target: Any, member: str,
                               indices: list,
                               keyword_args: Optional[list] = None) -> Any:
        """Build a MemberArrayRef over an existing member-access chain.

        The member array subscript ``obj%member(i)`` keeps the FULL target
        expression (e.g. ``arr(i)%member(j)`` → target=``arr(i)``), because
        flattening to a bare ``target_name`` loses the outer subscript.

        ``keyword_args`` carries the association of a member reference written
        ``o%binding(dummy=value)`` — the expression spelling of a type-bound
        call (F2018 R1031/R1033).  It is absent for an ordinary subscript.
        """
        node = {
            "__type__": "MemberArrayRef",
            "target": target,
            "member": (member or "").lower(),
            "indices": indices,
        }
        if keyword_args:
            node["keyword_args"] = keyword_args
        return node

    def _parse_indexed_target(self, name: str, target: Any) -> Any:
        """Parse ``target(...)`` array/substring access and any ``=`` assignment.

        ``target`` and the result are deliberately ``Any``: this path mixes
        live AST node objects (Identifier/ArrayRef/MemberAccess/SubstringRef,
        built and rewritten in place) with the serialized
        ``{"__type__": "MemberArrayRef", ...}`` dict that
        ``_make_member_array_ref`` returns — the same dual representation the
        rest of parse.json carries, so neither side can be narrowed.
        """
        self.advance()  # consume (
        _paren_args: list = []
        indices = self._parse_expression_list(parens=_paren_args)
        self.expect(TokenKind.DELIMITER, ")")

        # Array reference (also applies to member access like s%flags(1)).
        if isinstance(target, Identifier):
            target = ArrayRef(name=name, indices=indices)
            self._bind_native_expression_list_slot(indices, target, "indices")
        elif isinstance(target, MemberAccess):
            target = self._make_member_array_ref(
                target.target, target.member, indices)
            self._bind_native_expression_list_slot(indices, target, "indices")

        # %member or .member after array subscript: o%items(1)%value / pts(i).x
        while self.match(TokenKind.DELIMITER, "%") \
                or self.match(TokenKind.DELIMITER, "."):
            self.advance()  # consume the % or . delimiter
            m = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                m = self.advance().value
            # Member array subscript directly after the member: arr(i)%m(j)
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                mindices = self._parse_expression_list()
                self.expect(TokenKind.DELIMITER, ")")
                target = self._make_member_array_ref(target, m.lower(), mindices)
                self._bind_native_expression_list_slot(
                    mindices, target, "indices")
            else:
                target = MemberAccess(target=target, member=m.lower())

        # Substring reference: name(indices)(start:end).
        # Only a parenthesized range containing ':' is a substring; a bare
        # ``(i)`` is an array subscript on the object (e.g. a member array
        # ``arr(i)%member(j)``), never a Fortran substring (which requires
        # ``s(i:j)``).
        if self.match(TokenKind.DELIMITER, "("):
            saved_pos = self.pos
            self.advance()
            start = (None if self.match(TokenKind.DELIMITER, ":")
                     else self.parse_expression())
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
                end = (None if self.match(TokenKind.DELIMITER, ")")
                       else self.parse_expression())
                self.expect(TokenKind.DELIMITER, ")")
                target = SubstringRef(target=target, start=start, end=end)
            else:
                # Not a substring: rewind and parse as an object subscript.
                self.pos = saved_pos
                self.advance()
                obj_indices = self._parse_expression_list()
                self.expect(TokenKind.DELIMITER, ")")
                if isinstance(target, MemberAccess):
                    target = self._make_member_array_ref(
                        target.target, target.member, obj_indices)
                else:
                    target = self._make_member_array_ref(
                        target, "", obj_indices)
                self._bind_native_expression_list_slot(
                    obj_indices, target, "indices")

        if self.match(TokenKind.OPERATOR, "="):
            self.advance()
            # ``=>`` (R911 pointer assignment), the same continuation the
            # bare-name path above performs.  A designator's member/subscript
            # chain reaches THIS method, so without it ``obj%p => target``
            # was parsed as an intrinsic assignment whose value the following
            # ``>`` could not form — a null-valued Assignment that lowered to
            # nothing (measured: gap_dg_pr85786's ``cs%v(2)%p => f_ptr``).
            if self.match(TokenKind.OPERATOR, ">"):
                self.advance()
                return PointerAssignment(
                    target=target, value=self.parse_expression())
            return Assignment(target=target, value=self.parse_expression())
        if isinstance(target, dict) and target.get("__type__") == "ArrayRef":
            return FunctionCall(name=name, args=indices,
                                paren_args=_paren_args)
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

        args: list = []
        alt_labels: list = []
        keyword_args: list = []
        paren_args: list = []
        by_val_args: list = []

        # F2018 R1521: ``procedure-designator`` may be a data-ref's last
        # component (``CALL test%test(error)``).  Without this the ``%`` ended
        # the statement, so the call became ``CALL test`` — the ADDRESS OF
        # THE STRUCTURE invoked as a function and every actual argument
        # silently dropped (test-drive's run_unittest does exactly this
        # through ``unittest_type%test``).
        called_via = None
        if self._call_designator_is_component():
            designator: ASTNode = Identifier(name=name)
            if self.match(TokenKind.DELIMITER, "("):
                # Subscripted base (``CALL suites(i)%collect(...)``): the
                # parentheses are known to be followed by ``%``, so they are
                # the base's subscript, not the call's argument list.
                self.advance()  # (
                idx = self._parse_expression_list()
                self.expect(TokenKind.DELIMITER, ")")
                designator = ArrayRef(name=name, indices=idx)
                self._bind_native_expression_list_slot(idx, designator, "indices")
            while self.match(TokenKind.DELIMITER, "%"):
                self.advance()  # %
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    name = self.advance().value
                else:
                    name = ""
                if self._subscript_followed_by_percent():
                    # A SUBSCRIPTED intermediate member (``CALL self%v(i)%f%destroy()``
                    # / ``CALL ast%rast(i)%write(unit)``).  The parentheses
                    # here are that member's subscript — the ``%`` after the
                    # matching ``)`` proves it — so they must not be left for
                    # the argument-list branch below, which took them as the
                    # call's own actuals and dropped every later part-ref
                    # (measured: gap_dg_pr86760's ``self%v(i)%f%destroy()``
                    # emitted ``...self.v)(&i)``).
                    self.advance()  # (
                    idx = self._parse_expression_list()
                    self.expect(TokenKind.DELIMITER, ")")
                    designator = self._make_member_array_ref(
                        designator, name.lower(), idx)
                    self._bind_native_expression_list_slot(
                        idx, designator, "indices")
                else:
                    designator = MemberAccess(target=designator,
                                              member=name.lower())
            called_via = designator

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
                # Fortran keyword argument: ``NAME = expr``.  Detected
                # BEFORE parse_expression, which would otherwise consume
                # ``C=3`` as a BinaryOp("=","C",3) and lose the keyword
                # entirely — the argument then went to the first dummy by
                # position, silently swapping values (round-25 audit, F5).
                # Recognized only for IDENTIFIER = <not another '='>: a
                # comparison like ``A(1) == B`` and a named-constant
                # expression must not be mistaken for a keyword.
                _kw = None
                if (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                        and self.pos + 1 < len(self.tokens)
                        and self.tokens[self.pos + 1].kind == TokenKind.OPERATOR
                        and self.tokens[self.pos + 1].value == "="):
                    _kw = str(self.peek().value).lower()
                    self.advance()  # the name
                    self.advance()  # '='
                # ``%VAL(expr)`` — the legacy DEC/Intel extension: the actual
                # crosses BY VALUE regardless of the callee's declaration.
                # Without this branch ``%`` was read as a member chain, the
                # whole actual was consumed as a data-ref and dropped, so the
                # emitted call passed nullptr where the callee reads the value
                # (gap_dg_c_by_val_5 SIGSEGV'd on the dereference).  The flag
                # is recorded per ARGUMENT SLOT — the expression inside is an
                # ordinary actual.
                _by_val = False
                _save_val = self.pos
                _t = self.peek()
                if (str(_t.value).upper() == "%VAL"
                        or (str(_t.value) == "%"
                            and self.pos + 1 < len(self.tokens)
                            and str(self.tokens[self.pos + 1].value).upper()
                            == "VAL")):
                    _by_val = True
                    if str(_t.value) == "%":
                        self.advance()  # '%'
                    self.advance()  # 'VAL'
                    if self.match(TokenKind.DELIMITER, "("):
                        self.advance()  # '('
                    else:
                        _by_val = False
                        self.pos = _save_val
                # Regular argument: use parse_expression to handle
                # identifiers, literals, binary ops (2*5-4), etc.
                # A parenthesized actual is an EXPRESSION, not a designator
                # (``CALL foo((x), x)``) — see ``Call.paren_args``.
                _paren = (self.peek().kind == TokenKind.DELIMITER
                          and self.peek().value == "(")
                expr = self.parse_expression()
                if _by_val:
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()  # close the %VAL( group
                if expr is not None:
                    if _kw is not None:
                        keyword_args.append((_kw, len(args)))
                    if _paren:
                        paren_args.append(len(args))
                    if _by_val:
                        by_val_args.append(len(args))
                    args.append(expr)
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()

        return Call(name=name, args=args, alternate_return_labels=alt_labels,
                    keyword_args=keyword_args, called_via=called_via,
                    paren_args=paren_args, by_val_args=by_val_args)

    def _call_designator_is_component(self) -> bool:
        """True when a CALL's designator continues with a ``%`` component.

        Stops at the token after the designator name (or after its
        parenthesized subscript): ``CALL test%test(error)`` and
        ``CALL suites(i)%collect(...)`` say yes, ``CALL foo(1)`` says no —
        the parentheses there are the call's own argument list.
        """
        tok = self.tokens[self.pos] if self.pos < len(self.tokens) else None
        if tok is not None and tok.kind == TokenKind.DELIMITER \
                and tok.value == "%":
            return True
        return self._subscript_followed_by_percent()

    def _subscript_followed_by_percent(self) -> bool:
        """True when the ``(`` at the cursor closes before a ``%``.

        That is the ONE fact separating a member/main-object SUBSCRIPT
        (``a%b(i)%c`` — the parentheses belong to ``b``) from a CALL's own
        argument list (``a%b(i)`` — nothing follows the ``)``).  Both the
        base-subscript check and the per-member check read it here so the
        two cannot disagree about the same parentheses.  A cursor that is
        not on ``(`` is not a subscript at all.
        """
        p = self.pos
        if not (p < len(self.tokens)
                and self.tokens[p].kind == TokenKind.DELIMITER
                and self.tokens[p].value == "("):
            return False
        depth = 0
        while p < len(self.tokens):
            t = self.tokens[p]
            if t.kind == TokenKind.DELIMITER:
                if t.value == "(":
                    depth += 1
                elif t.value == ")":
                    depth -= 1
                    if depth == 0:
                        break
            p += 1
        p += 1  # step past the matching ')'
        return (p < len(self.tokens)
                and self.tokens[p].kind == TokenKind.DELIMITER
                and self.tokens[p].value == "%")

    # ── ALLOCATE / DEALLOCATE ──────────────────────────────────

    #: F2018 R928 ``alloc-opt`` keywords.  The alloc-opt-list is a SIBLING of
    #: the allocation-list (R927), so one of these names opening an option is
    #: never an allocation OBJECT — reading it as one emitted the keyword as a
    #: variable (``f2c_r4 source = {0}; source.resize();``).
    _ALLOC_OPT_KEYWORDS = ("STAT", "SOURCE", "MOLD", "ERRMSG")

    def _try_parse_allocate_opt(self) -> Optional[tuple]:
        """Parse one ALLOCATE ``alloc-opt`` (R928), or return None.

        The production is answered by its STRUCTURE — one of
        ``_ALLOC_OPT_KEYWORDS`` followed by ``=`` — not by the keyword text
        alone.  An allocation object may legitimately be called ``source`` or
        ``stat`` (Fortran reserves none of these names), and it is followed by
        ``(``/``%``/``,``/``)`` instead, so the two lists cannot be confused:
        ``ALLOCATE(source(3))`` is one allocation, ``ALLOCATE(a, source=b)`` is
        an option.

        Returns ``(keyword, value)``; ``STAT`` keeps its historical bare-name
        string (its lowering resolves the name through ``cpp_name``), while the
        ``source-expr`` options return the parsed expression node.  On success
        the keyword and ``=`` are consumed; on failure the position is
        untouched.
        """
        tok = self.peek()
        if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return None
        keyword = tok.value.upper()
        if keyword not in self._ALLOC_OPT_KEYWORDS:
            return None
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if nxt is None or nxt.kind != TokenKind.OPERATOR or nxt.value != "=":
            return None
        self.advance()  # the keyword
        self.advance()  # =
        if keyword == "STAT":
            return keyword, str(self.advance().value)
        return keyword, self.parse_expression()

    def parse_allocate(self) -> Allocate:
        """Parse ALLOCATE statement: ALLOCATE(var(sizes), ... [, STAT=status])

        Also handles the type-spec form ``ALLOCATE(CHARACTER(LEN=expr) ::
        var, ...)`` where the CHARACTER length applies to every allocation
        target in the list.

        The trailing ``alloc-opt-list`` (R928: ``STAT=`` / ``SOURCE=`` /
        ``MOLD=`` / ``ERRMSG=``) is a SIBLING of the allocation list, so it is
        recognized with the allocation list still open: an option is never a
        second allocation target.  Reading ``source=from%dbl_value`` as one
        emitted the keyword itself as a variable and dropped the expression
        behind it (``f2c_r4 source = {0}; source.resize();``).
        """
        self.advance()  # consume ALLOCATE
        self.expect(TokenKind.DELIMITER, "(")
        allocations = []
        stat_var = ""
        source = None
        mold = None
        errmsg = None
        char_len = None
        character_selector_slot_index: int | None = None
        alloc_type_name = ""
        while not self.match(TokenKind.DELIMITER, ")"):
            # R928 alloc-opt.  Answered before the allocation item, because
            # the two productions start with the same kind of token.
            opt = self._try_parse_allocate_opt()
            if opt is not None:
                keyword, value = opt
                if keyword == "STAT":
                    stat_var = value
                elif keyword == "SOURCE":
                    source = value
                elif keyword == "MOLD":
                    mold = value
                elif keyword == "ERRMSG":
                    # R928's ERRMSG= receives the error-condition message
                    # when the statement fails (F2018 9.7.1.1).  It is kept,
                    # not merely consumed: dropping it left the variable
                    # holding whatever the program had put there before
                    # (gap_dg_allocate_alloc_opt_3).
                    errmsg = value
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                continue
            # ``CHARACTER(LEN=expr) ::`` type-spec: one per ALLOCATE, before
            # the allocation list; its length applies to every target.
            if char_len is None:
                ts_len = self._try_parse_allocate_type_spec()
                if ts_len is not None:
                    char_len, character_selector_slot_index = ts_len
                    continue
                alloc_type = self._try_parse_allocate_general_type_spec()
                if alloc_type is not False:
                    alloc_type_name = alloc_type
                    continue
            item = self._parse_allocate_item()
            if item is not None:
                allocation = {"name": item[0], "shape": item[1],
                              "target": item[2], "char_len": char_len,
                              "alloc_type": alloc_type_name}
                allocations.append(allocation)
            elif self._skip_allocate_unknown():
                break
            else:
                continue
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        allocate = Allocate(allocations=allocations, stat_var=stat_var,
                            source=source, mold=mold, errmsg=errmsg)
        if character_selector_slot_index is not None:
            selector_slots = self._native_type_selector_slots
            if not 0 <= character_selector_slot_index < len(selector_slots):
                raise ValueError("ALLOCATE character selector slot was rolled back")
            selector_slots[character_selector_slot_index] = replace(
                selector_slots[character_selector_slot_index], owner=allocate,
                field_key="length_selector")
        return allocate

    def _try_parse_allocate_general_type_spec(self) -> Any:
        """Consume a non-CHARACTER ALLOCATE type-spec (F2018 R927).

        ``ALLOCATE(t3 :: x)``, ``ALLOCATE(class(foo) :: x)``,
        ``ALLOCATE(type(bar) :: x(3))``: the spec is a derived-type (or
        ``CLASS``/``TYPE``) specification followed by ``::``, and it states
        the DYNAMIC type the object is allocated with (F2018 9.7.1.2) — it is
        not an allocation target.

        Without this the type name was read as the target: ``t3 :: t``
        produced an allocation of ``t3`` with a bare ``:: t`` left over, so
        the emitted code resized the TYPE NAME and never touched ``t``
        (``t3.resize();`` — measured on gap_dg_class_allocate_18 and the
        neighbouring class/type allocations).  The target then stayed
        unallocated, which is exactly what the program's next statement
        inspected.

        Returns the declared TYPE NAME of the spec (``""`` for
        ``class(...)``, whose dynamic type the target's own descriptor
        holds), and restores the position and returns False otherwise.  The
        name IS recorded and carried to the allocation item: it is the
        DYNAMIC type a ``class(t)`` target takes (F2018 9.7.1.2), which the
        target's declaration cannot answer.
        """
        tok = self.peek()
        if tok.kind not in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
            return False
        save = self.pos
        word = tok.value.upper()
        if word in ("CLASS", "TYPE"):
            self.advance()
            if not self.match(TokenKind.DELIMITER, "("):
                self.pos = save
                return False
            self.advance()  # (
            _words = []
            depth = 1
            while depth and self.peek().kind not in (TokenKind.EOF,
                                                     TokenKind.EOL):
                t = self.advance()
                if t.kind == TokenKind.DELIMITER and t.value == "(":
                    depth += 1
                elif t.kind == TokenKind.DELIMITER and t.value == ")":
                    depth -= 1
                elif depth == 1:
                    _words.append(str(t.value))
            if depth:
                self.pos = save
                return False
            # ``class(t)`` states no type: the target's dynamic type may be
            # any extension of ``t`` and only its tag says which.
            type_name = ("" if word == "CLASS"
                         else "".join(_words).strip().lower())
        else:
            # A bare derived-type name: a name followed by ``,`` or ``)`` is
            # an allocation TARGET, not a type-spec, and only ``::`` settles
            # the difference.
            type_name = str(tok.value).strip().lower()
            self.advance()
        if not (self.match(TokenKind.DELIMITER, ":")
                and self.pos + 1 < len(self.tokens)
                and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER
                and self.tokens[self.pos + 1].value == ":"):
            self.pos = save
            return False
        self.advance()
        self.advance()
        return type_name

    def _try_parse_allocate_type_spec(self) -> Optional[tuple[Any, int]]:
        """Parse an ALLOCATE type-spec ``CHARACTER(char-selector) ::``.

        The char-selector is a selector LIST (F2018 R721), not a single
        specifier: ``(LEN=value)``, ``(value)``, ``(LEN=value, KIND=expr)``,
        ``(KIND=expr, LEN=value)`` and ``(KIND=expr)`` are all legal — so
        KIND may lead the list, and either selector may be the only one.

        Returns the compatibility length expression and its native selector
        slot index, or None when the current position is not a CHARACTER
        type-spec. On success consumes the type-spec and the ``::``; on
        failure restores the token position.
        """
        tok = self.peek()
        if tok.kind not in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) \
                or tok.value.upper() != "CHARACTER":
            return None
        save = self.pos
        self.advance()  # CHARACTER
        if not self.match(TokenKind.DELIMITER, "("):
            self.pos = save
            return None
        selector_slots = self._native_type_selector_slots
        selector_start = len(selector_slots)
        length, length_name, length_inquiry, length_expr, _, _ = \
            self._parse_character_length("CHARACTER")
        if not (self.match(TokenKind.DELIMITER, ":")
                and self.pos + 1 < len(self.tokens)
                and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER
                and self.tokens[self.pos + 1].value == ":"):
            self.pos = save
            return None
        self.advance()
        self.advance()
        if length_expr is not None:
            compatibility_length = length_expr
        elif length_name and length_inquiry:
            compatibility_length = FunctionCall(
                name="len", args=[Identifier(name=length_name)])
        elif length_name:
            compatibility_length = Identifier(name=length_name)
        else:
            compatibility_length = Literal(
                value=0 if length < 0 else length, lit_type="INTEGER")
        matching = [index for index in range(selector_start, len(selector_slots))
                    if selector_slots[index].native_result.selector.value
                    == "character_length"]
        if len(matching) != 1:
            raise ValueError(
                "ALLOCATE CHARACTER type-spec did not produce one native selector slot")
        return compatibility_length, matching[0]

    def _parens_followed_by_member(self) -> bool:
        """Does the ``(`` at the cursor close and then continue a member chain?

        Called with the ``(`` NOT yet consumed.  True when the matching ``)``
        is followed by ``%``/``.`` — i.e. the group is a SUBSCRIPT of the
        designator so far, not the trailing shape of an ALLOCATE item.
        """
        depth = 0
        p = self.pos
        while p < len(self.tokens):
            t = self.tokens[p]
            if t.kind == TokenKind.DELIMITER:
                if t.value == "(":
                    depth += 1
                elif t.value == ")":
                    depth -= 1
                    if depth == 0:
                        break
            p += 1
        return (depth == 0 and p + 1 < len(self.tokens)
                and self.tokens[p + 1].kind == TokenKind.DELIMITER
                and self.tokens[p + 1].value in ("%", "."))

    def _parse_allocate_item(self) -> Optional[tuple]:
        """Parse one ALLOCATE item (varname / varname(shape) / v%name(shape)).

        Returns ``(name, shape, target_ast)`` where *target_ast* is the full
        allocation target expression when it is a member chain
        (``v%data`` / ``arr(i)%member``); *name* stays the historical flat
        form for the bare-variable path (``arr`` / ``v%data``).
        """
        if self.peek().kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return None
        alloc_name = self.advance().value.lower()
        alloc_shape = []
        # The allocate-target chain is walked through different node types
        # (Identifier → MemberAccess → ArrayRef), so both hold the base
        # ASTNode, not whichever branch ran first.
        base: ASTNode
        target_ast: Optional[ASTNode] = None

        # Distinguish ``arr(shape)`` from ``arr(i)%member(shape)``: when the
        # parentheses after the name are followed by ``%``/``.`` they are the
        # outer array subscript of the allocation base, NOT the shape.
        parens_are_index = (self.match(TokenKind.DELIMITER, "(")
                            and self._parens_followed_by_member())

        if parens_are_index:
            # arr(i)%member(shape) / arr(i)%member%sub(shape)
            self.advance()  # consume (
            outer_idx = self._parse_expression_list()
            self.expect(TokenKind.DELIMITER, ")")
            base = ArrayRef(name=alloc_name, indices=outer_idx)
            self._bind_native_expression_list_slot(outer_idx, base, "indices")
            while self.match(TokenKind.DELIMITER, "%") \
                    or self.match(TokenKind.DELIMITER, "."):
                self.advance()
                m = ""
                if self.peek().kind in (TokenKind.IDENTIFIER,
                                        TokenKind.KEYWORD):
                    m = self.advance().value
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    # The allocation shape is a subscript-triplet list, so it
                    # is parsed by the SAME authority array subscripts use
                    # (_parse_expression_list, which yields [[lo, hi(, step)],
                    # ...]).  A plain parse_expression() loop has no concept of
                    # ':' — it returned None at the colon and the collector
                    # `break`ed, silently discarding the upper bound and every
                    # later dimension / allocation item (round-20 audit E1).
                    alloc_shape = self._parse_expression_list(capture_native_slot=False)
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                    target_ast = MemberAccess(target=base, member=m.lower())
                    break
                base = MemberAccess(target=base, member=m.lower())
            if target_ast is None:
                target_ast = base
        elif self.match(TokenKind.DELIMITER, "%") \
                or self.match(TokenKind.DELIMITER, "."):
            # v%data(shape) / v%data — member chain on a scalar base.
            base = Identifier(name=alloc_name)
            while self.match(TokenKind.DELIMITER, "%") \
                    or self.match(TokenKind.DELIMITER, "."):
                self.advance()
                m = ""
                if self.peek().kind in (TokenKind.IDENTIFIER,
                                        TokenKind.KEYWORD):
                    m = self.advance().value
                if self.match(TokenKind.DELIMITER, "(") \
                        and self._parens_followed_by_member():
                    # An INTERMEDIATE member's own subscript:
                    # ``T%Items(2)%P`` — the group is followed by ``%``, so it
                    # selects elements of Items and the chain continues.  It is
                    # not the allocation shape (which can only be written after
                    # the LAST member); reading it as the shape allocated the
                    # wrong object (measured: gap_dg_realloc_on_assign_32
                    # emitted ``t.items.resize(2)`` twice, so the second
                    # ALLOCATE never created ``p``).
                    self.advance()
                    _midx = self._parse_expression_list()
                    self.expect(TokenKind.DELIMITER, ")")
                    base = self._make_member_array_ref(
                        base, m.lower(), _midx)
                    self._bind_native_expression_list_slot(
                        _midx, base, "indices")
                    continue
                if self.match(TokenKind.DELIMITER, "(") \
                        and self._parens_followed_by_member():
                    # An INTERMEDIATE member's own subscript — see the scalar
                    # branch above.
                    self.advance()
                    _midx = self._parse_expression_list()
                    self.expect(TokenKind.DELIMITER, ")")
                    base = self._make_member_array_ref(base, m.lower(), _midx)
                    self._bind_native_expression_list_slot(
                        _midx, base, "indices")
                    continue
                if self.match(TokenKind.DELIMITER, "("):
                    # Member shape: %member(shape...) — the allocation shape.
                    self.advance()
                    # The allocation shape is a subscript-triplet list, so it
                    # is parsed by the SAME authority array subscripts use
                    # (_parse_expression_list, which yields [[lo, hi(, step)],
                    # ...]).  A plain parse_expression() loop has no concept of
                    # ':' — it returned None at the colon and the collector
                    # `break`ed, silently discarding the upper bound and every
                    # later dimension / allocation item (round-20 audit E1).
                    alloc_shape = self._parse_expression_list(capture_native_slot=False)
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                    target_ast = MemberAccess(target=base, member=m.lower())
                    break
                base = MemberAccess(target=base, member=m.lower())
            if target_ast is None:
                target_ast = base
                alloc_name = self._flatten_alloc_name(base)
        elif self.match(TokenKind.DELIMITER, "("):
            # Bare array: arr(shape) — the parentheses are the shape.
            self.advance()
            # Subscript-triplet authority — see the member-shape branch.
            alloc_shape = self._parse_expression_list(capture_native_slot=False)
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
        return alloc_name, alloc_shape, target_ast

    def _flatten_alloc_name(self, node: ASTNode) -> str:
        """Flatten a member chain to the historical ``base%member`` string."""
        parts = []
        while isinstance(node, MemberAccess):
            parts.append(node.member)
            node = node.target
        if isinstance(node, Identifier):
            parts.append(node.name)
        return "%".join(reversed(parts))

    def _skip_allocate_unknown(self) -> bool:
        """Skip an unrecognized ALLOCATE token to the next comma or ``)``."""
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            if self.match(TokenKind.DELIMITER, ")") \
                    or self.match(TokenKind.DELIMITER, ","):
                break
            self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
            return True  # reached the end of the allocate list
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()
        return False

    def parse_deallocate(self) -> Deallocate:
        """Parse DEALLOCATE statement: DEALLOCATE(var, ... [, STAT=status])

        Allocation objects are structured exactly like ALLOCATE's
        (``{"name", "shape", "target"}``): a deallocation target may be a
        member chain with an outer subscript (``P(1)%A``), which the
        historical flat-name parse dropped (``P(1)%A`` became ``P``,
        releasing the whole array instead of the component —
        gap_derived_type_alloc_array_elem_variant).
        """
        self.advance()  # consume DEALLOCATE
        self.expect(TokenKind.DELIMITER, "(")
        allocations = []
        stat_var = ""
        errmsg = None
        while not self.match(TokenKind.DELIMITER, ")"):
            # The deallocation's ``dealloc-opt`` list (R933: STAT= / ERRMSG=)
            # is answered by structure — keyword then ``=`` — exactly as
            # ALLOCATE's is, so a deallocation object that happens to be
            # named ``stat`` is not mistaken for the option.
            opt = self._try_parse_allocate_opt()
            if opt is not None:
                keyword, value = opt
                if keyword == "STAT":
                    # Stat-variable NAME, like the ALLOCATE path above: the
                    # field is a str and the consumer (ast_to_hir
                    # _convert_deallocate) does str(node["stat_var"]).
                    stat_var = value
                elif keyword == "ERRMSG":
                    errmsg = value
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                continue
            item = self._parse_allocate_item()
            if item is not None:
                allocations.append({"name": item[0], "shape": item[1],
                                    "target": item[2]})
            elif not self._skip_allocate_unknown():
                break
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        return Deallocate(allocations=allocations, stat_var=stat_var,
                          errmsg=errmsg)

    def parse_nullify(self) -> ASTNode:
        """Parse NULLIFY statement: NULLIFY(pointer-object [, pointer-object ...])

        F2018 R939/R940: each ``pointer-object`` is a DESIGNATOR
        (``variable-name | structure-component``), not merely a bare name —
        so ``nullify(h%q)``, ``nullify(x%arr(i)%p)`` are as valid as
        ``nullify(p)``.  The designator is parsed by the SAME path every
        other data-ref statement uses (``parse_assignment_or_call``), so the
        member chain / subscript forms cannot drift from the rest of the
        parser.
        """
        self.advance()  # consume NULLIFY
        # NULLIFY always has a parenthesized list. But handle the case
        # where it might be parsed without parens (just skip to end of statement).
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            targets = []
            # Collect all comma-separated pointer-object designators
            while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                if self.match(TokenKind.DELIMITER, ")"):
                    break
                obj = self.parse_assignment_or_call()
                if obj is None:
                    break
                targets.append(obj)
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                break
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
            return NullifyStmt(targets=targets)
        else:
            # No parens — just consume remaining tokens until EOL
            self.skip_to_eol()
            return NullifyStmt(targets=[])

    # ── Control flow ───────────────────────────────────────────

    def _match_if_block_kw(self, keyword: str) -> Tuple[bool, int]:
        """Match block IF keyword (ENDIF/ELSE/ELSEIF/END) possibly preceded by a label.
        Also matches 'END IF' (two tokens).
        Returns (True, label_value) and consumes tokens on match, or (False, 0) without consuming."""
        tok = self.peek()
        if not tok:
            return False, 0

        if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            return self._match_labeled_block_kw(keyword, int(tok.value))
        return self._match_direct_block_kw(keyword)

    def _peek_keyword_after(self, offset: int = 1) -> Optional[Token]:
        """Peek the keyword *offset* tokens ahead; None when absent."""
        saved = self.pos
        self.pos += offset
        nxt = self.peek() if self.pos < len(self.tokens) else None
        self.pos = saved
        return nxt

    def _match_labeled_block_kw(self, keyword: str,
                                label_val: int) -> Tuple[bool, int]:
        """Match a label-prefixed block-IF keyword (incl. END IF / ELSE IF)."""
        nxt = self._peek_keyword_after(1)
        if nxt is None or nxt.kind != TokenKind.KEYWORD:
            return False, 0
        nkw = nxt.value.upper()
        if nkw == keyword:
            self.advance()  # consume label
            self.advance()  # consume keyword
            return True, label_val
        # "label END IF" / "label ELSE IF".
        if keyword == "ENDIF" and nkw == "END":
            after = self._peek_keyword_after(2)
            if after is not None and after.kind == TokenKind.KEYWORD \
                    and after.value.upper() == "IF":
                self.advance()  # consume label
                self.advance()  # consume END
                self.advance()  # consume IF
                return True, label_val
        if keyword == "ELSEIF" and nkw == "ELSE":
            after = self._peek_keyword_after(2)
            if after is not None and after.kind == TokenKind.KEYWORD \
                    and after.value.upper() == "IF":
                self.advance()  # consume label
                self.advance()  # consume ELSE
                self.advance()  # consume IF
                return True, label_val
        return False, 0

    def _match_direct_block_kw(self, keyword: str) -> Tuple[bool, int]:
        """Match a direct (unlabeled) block-IF keyword (incl. END IF)."""
        tok = self.peek()
        if tok.kind != TokenKind.KEYWORD:
            return False, 0
        kw = tok.value.upper()
        if kw == keyword:
            self.advance()
            return True, 0
        if keyword == "ENDIF" and kw == "END":
            nxt = self._peek_keyword_after(1)
            if nxt is not None and nxt.kind == TokenKind.KEYWORD \
                    and nxt.value.upper() == "IF":
                self.advance()  # consume END
                self.advance()  # consume IF
                return True, 0
        if keyword == "ELSEIF" and kw == "ELSE":
            nxt = self._peek_keyword_after(1)
            if nxt is not None and nxt.kind == TokenKind.KEYWORD \
                    and nxt.value.upper() == "IF":
                self.advance()  # consume ELSE
                self.advance()  # consume IF
                return True, 0
        return False, 0

    def _peek_if_end_labeled(self) -> Optional[Tuple[str, int]]:
        """Peek a label-prefixed ENDIF/ELSE/ELSEIF (e.g. ``100 ENDIF``).

        Returns ``(keyword, label)`` or None when the next token is not a
        labeled block keyword.
        """
        tok = self.peek()
        if tok.kind not in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            return None
        lbl = int(tok.value)
        saved = self.pos
        self.pos += 1
        nt = self.peek() if self.pos < len(self.tokens) else None
        self.pos = saved
        if not (nt and nt.kind == TokenKind.KEYWORD):
            return None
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
        return None

    def _peek_if_end(self) -> Tuple[Optional[str], int]:
        """Peek (don't consume) for ENDIF/ELSE/ELSEIF possibly with a label.

        Returns ``(keyword, label_value)`` or ``(None, 0)``.
        """
        tok = self.peek()
        if not tok:
            return None, 0
        if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            labeled = self._peek_if_end_labeled()
            if labeled is not None:
                return labeled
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

    def _consume_end_if(self, label_val: int, tgt_block: IfBlock) -> None:
        """Consume ENDIF (possibly with label prefix) and set label on the block."""
        tok = self.peek()
        if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            self.advance()  # consume label
        self.advance()  # consume ENDIF or END
        if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "IF":
            self.advance()  # consume IF after END
        if label_val:
            tgt_block.endif_label = label_val
        if self._open_construct_stack and self._open_construct_stack[-1] == "IF":
            self._open_construct_stack.pop()
            self._pop_if_branch()

    def _parse_if_statement(self, stmt_list: List[ASTNode]) -> None:
        """Parse one statement into ``stmt_list`` with its statement label."""
        _bl = self._consume_stmt_label()
        construct_name = self._try_parse_construct_name()
        stmt = self.parse_statement()
        if stmt is not None:
            self._attach_label_and_name(stmt, _bl, construct_name, stmt_list)
            stmt_list.append(stmt)
        else:
            # Unknown/construct-name-prefixed statement: consume the rest of
            # the line.  Without this, a ``name: DO`` inside an IF body
            # (``_try_parse_construct_name`` consumes ``name:`` only, while
            # ``parse_statement`` may refuse the next token) leaves the
            # parser on the same token forever.
            self.skip_to_eol()

    def _parse_if_then_fragment(self, stmt_list: List[ASTNode]) -> None:
        """Parse complete statements while a guarded fork owns a THEN body.

        A SourceChoice alternative is only a fragment of the surrounding IF
        construct.  Its ELSE/ELSEIF/END IF delimiters belong to the shared
        continuation and therefore cannot be consumed by an alternative.
        """
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            keyword, _label = self._peek_if_end()
            if keyword is not None:
                raise ParseError(
                    "guarded IF THEN alternative may not contain ELSE, ELSEIF, "
                    "or END IF before its shared continuation", self.peek())
            self._parse_if_statement(stmt_list)

    def _parse_if_else_fragment(self, if_block: IfBlock, *,
                                close_if: bool) -> None:
        """Resume an already-entered ELSE body at a guarded choice boundary."""
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            keyword, label = self._peek_if_end()
            if keyword == "ENDIF":
                if not close_if:
                    raise ParseError(
                        "guarded IF ELSE alternative may not contain END IF "
                        "before its shared continuation", self.peek())
                self._consume_end_if(label, if_block)
                self.skip_to_eol()
                break
            if keyword is not None:
                raise ParseError(
                    "guarded IF ELSE body cannot switch to another ELSE/ELSEIF "
                    "before its shared continuation", self.peek())
            self._parse_if_statement(if_block.else_body)

    def _parse_if_elseif_fragment(self, elseif_block: IfBlock) -> None:
        """Parse complete statements in an already-entered ELSE IF block."""
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            keyword, _label = self._peek_if_end()
            if keyword is not None:
                raise ParseError(
                    "guarded IF ELSEIF alternative may not contain ELSEIF, "
                    "ELSE, or END IF before its shared continuation", self.peek())
            self._parse_if_statement(elseif_block.then_body)

    def _continue_if_elseif(self, if_block: IfBlock,
                             elseif_block: IfBlock) -> None:
        """Consume the shared tail after an ELSEIF-body continuation."""
        active_block = elseif_block
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                return
            keyword, label = self._peek_if_end()
            if keyword == "ELSEIF":
                self._parse_if_elseif_body(if_block)
                active_block = if_block.else_if_blocks[-1]
                continue
            if keyword == "ELSE":
                self._parse_if_else_body(if_block)
                return
            if keyword == "ENDIF":
                self._consume_end_if(label, if_block)
                self.skip_to_eol()
                return
            self._parse_if_statement(active_block.then_body)

    def _parse_if_else_body(self, if_block: IfBlock) -> None:
        """Parse the ELSE branch of a block IF."""
        # Consume ELSE (possibly with label prefix)
        if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            self.advance()  # consume label
        self.advance()  # consume ELSE
        self._set_if_branch("ELSE")
        # Parse ELSE body
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            ekw, elbl = self._peek_if_end()
            if ekw in ("ENDIF", "ELSE"):
                if ekw == "ELSE":
                    break  # Allow ELSE (nested ELSE) - unusual but valid
                self._consume_end_if(elbl, if_block)
                break
            self._parse_if_statement(if_block.else_body)

    def _parse_if_elseif_body(self, if_block: IfBlock) -> None:
        """Parse an ELSEIF branch (condition + body) of a block IF."""
        self._set_if_branch("ELSEIF")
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
            ekw2, _ = self._peek_if_end()
            if ekw2 in ("ELSE", "ELSEIF", "ENDIF"):
                break
            self._parse_if_statement(eblock.then_body)

    def _parse_block_if_body(self, if_block: IfBlock) -> None:
        """Parse the THEN/ELSE/ELSEIF body of a block IF until ENDIF."""
        # Parse THEN body (until ELSEIF, ELSE, or ENDIF)
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            kw, lbl = self._peek_if_end()
            if kw == "ELSE":
                self._parse_if_else_body(if_block)
                break
            if kw == "ELSEIF":
                self._parse_if_elseif_body(if_block)
                # Don't break here — continue to ELSE/ELSEIF/ENDIF
            elif kw == "ENDIF":
                self._consume_end_if(lbl, if_block)
                self.skip_to_eol()
                break
            else:
                self._parse_if_statement(if_block.then_body)

    def _parse_logical_or_arith_if(self, condition: ASTNode) -> ASTNode:
        """Parse a logical IF or an arithmetic IF (label1, label2, label3).

        ``condition`` is the already-parsed ``IF (...)`` expression; the
        caller checks the guard and only calls this when one was produced.
        """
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

    def parse_if(self) -> ASTNode:
        """Parse IF statement (arithmetic, logical, or block)."""
        self.advance()  # IF

        if self.match(TokenKind.DELIMITER, "("):
            # IF (condition) THEN / IF (condition) stmt / Arithmetic IF
            self.advance()
            condition: Optional[ASTNode] = self.parse_expression()
            self.expect(TokenKind.DELIMITER, ")")
            if condition is None:
                # A malformed condition: the statement cannot be lowered, so
                # report it rather than constructing an IfBlock whose
                # condition is None (same failure mode as the missing '('
                # below).
                raise ParseError("Expected expression after IF (", self.peek())

            if self.match(TokenKind.KEYWORD, "THEN"):
                self.advance()
                # Block IF: IF (cond) THEN ... [ELSEIF ...] [ELSE ...] ENDIF
                if_block = IfBlock(condition=condition)
                self._open_construct_stack.append("IF")
                self._push_if_branch("THEN")
                self._parse_block_if_body(if_block)
                return if_block
            else:
                return self._parse_logical_or_arith_if(condition)
        else:
            raise ParseError("Expected ( after IF", self.peek())
    def _parse_select(self) -> ASTNode:
        """Parse SELECT CASE / SELECT TYPE / SELECT RANK construct."""
        self.advance()  # consume SELECT
        # CASE can be KEYWORD or IDENTIFIER (soft keyword).  TYPE and RANK
        # head the polymorphic constructs (F2018 11.1.3); RANK is a soft
        # keyword too, so the comparison is on the token's text.
        tok = self.peek()
        _head = tok.value.upper() if tok else ""
        if _head == "TYPE":
            return self._parse_select_type(is_rank=False)
        if _head == "RANK":
            return self._parse_select_type(is_rank=True)
        if not tok or _head != "CASE":
            msg = f"Expected 'CASE' after SELECT, got '{tok.value if tok else 'EOF'}'"
            self._emit_parse_error(msg, tok)
            raise ParseError(msg, tok)
        self.advance()
        self.expect(TokenKind.DELIMITER, "(")
        expr = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")
        # Do NOT skip to EOL: the SELECT CASE header may be followed on the
        # same line by semicolon-separated CASE headers (e.g. "SELECT CASE
        # (1); CASE (1); I=1"). The branch loop's skip_eol() handles EOL/';'
        # separators, mirroring IF/DO construct bodies.

        select_node = SelectCase(expression=expr)
        self._push_open_construct("SELECT")
        self._parse_select_branches(select_node)
        return select_node

    def _parse_select_type(self, is_rank: bool) -> SelectType:
        """Parse ``SELECT TYPE`` / ``SELECT RANK`` (F2018 11.1.3).

        Header: ``SELECT TYPE ( [associate-name =>] selector )``.  The
        selector itself is an ordinary expression; the associate name (when
        written) denotes it inside the branches, exactly as an ASSOCIATE
        name denotes its selector.
        """
        self.advance()  # TYPE / RANK
        self.expect(TokenKind.DELIMITER, "(")
        name = ""
        tok = self.peek()
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        nxt2 = self.tokens[self.pos + 2] if self.pos + 2 < len(self.tokens) else None
        if (tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and nxt is not None and nxt.kind == TokenKind.OPERATOR
                and nxt.value == "="
                and nxt2 is not None and nxt2.kind == TokenKind.OPERATOR
                and nxt2.value == ">"):
            # ``name => selector`` (``=>`` lexes as '=' then '>').
            name = self.advance().value.lower()
            self.advance()  # '='
            self.advance()  # '>'
            selector = self.parse_expression()
        else:
            selector = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")

        node = SelectType(selector=selector, name=name, is_rank=is_rank)
        self._push_open_construct("SELECT")
        self._parse_select_type_branches(node)
        return node

    def _parse_select_type_branches(self, node: SelectType) -> None:
        """Parse the guarded branches of a SELECT TYPE/RANK construct."""
        current_body: Optional[list] = None
        _iter = -1
        while self.peek().kind != TokenKind.EOF:
            self._require_progress(_iter)
            _iter = self.pos
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            tok = self.peek()
            kw = tok.value.upper()
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            nxtv = nxt.value.upper() if nxt is not None else ""
            # ── Construct end ──
            if kw == "ENDSELECT":
                self.advance()
                self.skip_to_eol()
                self._pop_open_construct("SELECT")
                break
            if kw == "END":
                save = self.pos
                self.advance()
                if (self.peek().kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and self.peek().value.upper() == "SELECT"):
                    self.advance()
                    self.skip_to_eol()
                    self._pop_open_construct("SELECT")
                    break
                # A bare END belongs to the enclosing unit.
                self.pos = save
                break
            # ── Branch headers ──
            guard: Optional[dict] = None
            if kw == "TYPE" and nxtv == "IS":
                self.advance()  # TYPE
                self.advance()  # IS
                guard = {"kind": "type_is", "spec": self._parse_guard_spec()}
            elif kw == "CLASS" and nxtv == "IS":
                self.advance()  # CLASS
                self.advance()  # IS
                guard = {"kind": "class_is", "spec": self._parse_guard_spec()}
            elif kw == "CLASS" and nxtv == "DEFAULT":
                self.advance()  # CLASS
                self.advance()  # DEFAULT
                guard = {"kind": "class_default", "is_default": True}
            elif kw == "RANK" and nxt is not None and nxt.value == "(":
                self.advance()  # RANK
                self.advance()  # (
                rtok = self.peek()
                if rtok.kind == TokenKind.OPERATOR and rtok.value == "*":
                    self.advance()
                    rank_val = None
                elif rtok.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                    self.advance()
                    rank_val = int(rtok.value)
                else:
                    raise ParseError("Expected rank number or '*'", rtok)
                self.expect(TokenKind.DELIMITER, ")")
                guard = {"kind": "rank", "rank": rank_val}
            elif kw == "RANK" and nxtv == "DEFAULT":
                self.advance()  # RANK
                self.advance()  # DEFAULT
                guard = {"kind": "class_default", "is_default": True}
            if guard is not None:
                body: list = []
                if guard.get("is_default"):
                    node.default_body = body
                else:
                    node.branches.append({"guard": guard, "body": body})
                current_body = body
                # No skip_to_eol: the header may be followed on the same line
                # by a ';'-separated body statement.
                continue
            # ── Body statement ──
            if current_body is None:
                raise ParseError(
                    f"Statement outside any SELECT {'RANK' if node.is_rank else 'TYPE'} "
                    f"branch", tok)
            _bl, _cn, stmt = self._parse_body_stmt()
            if stmt is not None:
                self._attach_label(stmt, _bl)
                self._attach_construct_name(stmt, _cn)
                if isinstance(stmt, (list, tuple)):
                    current_body.extend(stmt)
                else:
                    current_body.append(stmt)
            else:
                self.skip_to_eol()

    def _parse_guard_spec(self) -> str:
        """Read ``( type-spec )`` and return it as normalized lowercase text.

        The guard's type-spec is either an intrinsic type (with an optional
        kind/length selector) or a derived-type name.  Both are kept as the
        text the source wrote, joined without whitespace, which is what the
        HIR/type layers compare against: ``integer``, ``character(*)``,
        ``real(kind=8)``, ``mytype``.
        """
        self.expect(TokenKind.DELIMITER, "(")
        parts: list = []
        depth = 1
        while True:
            t = self.peek()
            if t.kind == TokenKind.EOF:
                raise ParseError("Unterminated type-spec in SELECT TYPE guard", t)
            if t.kind == TokenKind.DELIMITER and t.value == "(":
                depth += 1
            elif t.kind == TokenKind.DELIMITER and t.value == ")":
                depth -= 1
                if depth == 0:
                    self.advance()
                    break
            parts.append(str(t.value))
            self.advance()
        return "".join(parts).lower()

    def _peek_case_or_end(self) -> Tuple[Optional[str], Any]:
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
                    # ``self.pos`` is the LABEL (restored above), so the
                    # token after END is at +2 — at +1 is END itself, and
                    # reading it there made a labelled ``10 END SELECT``
                    # report no label at all.
                    saved2 = self.pos + 2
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

    def _parse_case_selector(self) -> List[dict]:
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

    def _flush_case(self, select_node: SelectCase, current_selectors: Any,
                    current_body: List[ASTNode],
                    is_default: bool) -> None:
        """Flush the last parsed case into the select node."""
        if current_selectors is not None:
            if is_default:
                select_node.default_body = current_body
            else:
                select_node.cases.append((current_selectors, current_body))

    def _parse_select_branches(self, select_node: SelectCase) -> None:
        """Parse SELECT CASE branches into *select_node*."""
        # _flush_case/SelectCase.cases both type the body as List[ASTNode].
        current_body: List[ASTNode] = []
        current_selectors = None
        is_default = False
        # Any iteration that consumes no token would re-parse the same one
        # forever; the fall-through below can leave the cursor put (see
        # _require_progress).
        _iter = -1
        while self.peek().kind != TokenKind.EOF:
            self._require_progress(_iter)
            _iter = self.pos
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            kw, lbl = self._peek_case_or_end()
            if kw == "CASE":
                self._flush_case(select_node, current_selectors, current_body, is_default)
                if lbl:
                    self.advance()  # consume label
                self.advance()  # consume CASE
                current_selectors = self._parse_case_selector()
                current_body = []
                is_default = len(current_selectors) == 1 and current_selectors[0].get('is_default', False)
                # Do NOT skip to EOL here: the CASE header may be followed on
                # the same line by semicolon-separated body statements
                # (e.g. "CASE (1); I=1; J=1"). The loop's skip_eol() handles
                # EOL/';' separators, and body statements fall through to the
                # generic statement branch below.
            elif kw == "DEFAULT":
                self._flush_case(select_node, current_selectors, current_body, is_default)
                if lbl:
                    self.advance()
                self.advance()  # consume DEFAULT
                current_selectors = [{'is_default': True}]
                current_body = []
                is_default = True
                # Same as CASE: do not skip to EOL so that semicolon-separated
                # body statements on the DEFAULT line are parsed.
            elif kw == "ENDSELECT":
                self._flush_case(select_node, current_selectors, current_body, is_default)
                # A label on END SELECT is a GOTO target that means "just
                # after the construct" (F2018 11.1.6.2), so the block must
                # carry it — the same fact ``IfBlock.endif_label`` carries
                # for END IF (measured: gap_dg_goto_2, whose
                # ``goto 10`` / ``10 end select`` left label_10 undefined).
                select_node.end_label = lbl or 0
                if lbl:
                    self.advance()
                if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "ENDSELECT":
                    self.advance()
                else:
                    self.advance()  # END
                    self.expect(TokenKind.KEYWORD, "SELECT")
                self.skip_to_eol()
                self._pop_open_construct("SELECT")
                break
            else:
                _bl, _cn, stmt = self._parse_body_stmt()
                if stmt:
                    self._attach_label(stmt, _bl)
                    self._attach_construct_name(stmt, _cn)
                    current_body.append(stmt)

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

        # WHERE construct.
        return self._parse_where_body(mask_expr)

    def _parse_where_body(self, mask_expr: Any) -> WhereConstruct:
        """Parse a WHERE construct body until ``END WHERE`` (ELSEWHERE-aware)."""
        self.advance()  # consume EOL
        self._push_open_construct("WHERE")
        node = WhereConstruct(mask_expr=mask_expr)
        in_elsewhere = False  # True when parsing an ELSEWHERE branch
        # Same liveness obligation as SELECT: the fall-through below can leave
        # the cursor put (see _require_progress).
        _iter = -1
        while self.peek().kind != TokenKind.EOF:
            self._require_progress(_iter)
            _iter = self.pos
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD:
                kw = tok.value.upper()
                if kw == "ELSEWHERE":
                    self.advance()  # consume ELSEWHERE
                    cond = None
                    # Optional mask: ELSEWHERE (mask).
                    if self.peek().kind == TokenKind.DELIMITER \
                            and self.peek().value == "(":
                        self.advance()
                        cond = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                    self.skip_to_eol()
                    node.elsewhere_body.append((cond, []))
                    in_elsewhere = True
                    continue
                if kw == "ENDWHERE":
                    # ``ENDWHERE`` is one word (FORTRAN_KEYWORDS), and Fortran
                    # spells the end of this construct either way (F2018 R1047
                    # ``end-where-stmt -> END WHERE``, where the blanks are
                    # optional).  Without this arm the block never terminated:
                    # every following statement — including the next WHERE and
                    # the whole CONTAINS section — was parsed into this body,
                    # so a contained function vanished from the unit tree and
                    # the program's second WHERE nested inside the first's
                    # ELSEWHERE (measured: gap_dg_where_1).
                    self.advance()
                    self._pop_open_construct("WHERE")
                    break
                if kw == "END":
                    saved = self.pos
                    self.advance()
                    if (self.peek().kind == TokenKind.KEYWORD
                            and self.peek().value.upper() == "WHERE"):
                        self.advance()  # consume WHERE
                        self._pop_open_construct("WHERE")
                        break
                    self.pos = saved  # not END WHERE, restore
            # Parse a regular statement.
            _bl, _cn, stmt = self._parse_body_stmt()
            if stmt:
                self._attach_label(stmt, _bl)
                self._attach_construct_name(stmt, _cn)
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
        indices, mask = self._parse_forall_indices()
        self.expect(TokenKind.DELIMITER, ")")

        # Distinguish FORALL statement from FORALL construct:
        # Statement: body follows on same line (next token is not EOL)
        # Construct: body follows on subsequent lines (next token is EOL)
        if self.peek().kind != TokenKind.EOL:
            # FORALL statement: parse the single assignment on the same line
            stmt = self.parse_statement()
            return ForallConstruct(indices=indices, mask=mask, body=[stmt] if stmt else [])

        return self._parse_forall_body(indices, mask)

    def parse_associate_construct(self) -> AssociateConstruct:
        """Parse ``ASSOCIATE (name => selector [, ...]) ... END ASSOCIATE``.

        F2003 8.1.3: each associate name is a symbol that, inside the block,
        denotes its selector.  ALForce has no block scoping (same as BLOCK),
        so the node is flattened into the enclosing body by the AST→HIR
        bridge; the bridge is also what binds each name to its selector, so
        the name resolves through the alias instead of being an untyped
        reference (H007/H008).

        Both ``END ASSOCIATE`` and the single-token ``ENDASSOCIATE`` close
        the construct (gfortran accepts both, verified).  A bare ``END`` is
        left for the enclosing unit — it is that unit's END, not ours.
        """
        self.advance()  # consume ASSOCIATE
        if not self.match(TokenKind.DELIMITER, "("):
            raise ParseError("Expected '(' after ASSOCIATE", self.peek())
        self.advance()  # consume (

        associations: List[Association] = []
        while True:
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == ")":
                self.advance()
                break
            if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                raise ParseError("Expected associate name", tok)
            assoc_name = self.advance().value.lower()
            # ``=>`` lexes as the two OPERATOR tokens '=' '>'.
            if not self.match(TokenKind.OPERATOR, "="):
                raise ParseError(
                    f"Expected '=>' after associate name '{assoc_name}'",
                    self.peek())
            self.advance()
            if not self.match(TokenKind.OPERATOR, ">"):
                raise ParseError(
                    f"Expected '=>' after associate name '{assoc_name}'",
                    self.peek())
            self.advance()
            _sel_start = self.pos
            target = self.parse_expression()
            # A parenthesized SELECTOR (``associate (q => (p))``) makes the
            # associate name a VALUE, not a designator, so its array bounds
            # are the construct's own (1-based) rather than the designator's
            # (F2018 11.1.3 + 9.7.1.1).  The expression parser drops the
            # parentheses, so the fact is recorded here where they are still
            # visible — the same reason ``Call.paren_args`` exists.
            _paren = self._selector_was_parenthesized(_sel_start, target)
            associations.append(Association(
                name=assoc_name, target=target,
                selector_parenthesized=_paren))
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
                break
            raise ParseError("Expected ',' or ')' in ASSOCIATE selector list",
                             self.peek())
        self.skip_to_eol()

        stmts: List[ASTNode] = []
        self._push_open_construct("ASSOCIATE")
        end_label = 0
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            tok = self.peek()
            # A LABEL on the END ASSOCIATE statement (``1 END ASSOCIATE``) is
            # a legal GOTO target: it denotes the statement just after the
            # construct.  Consume it here — falling through to
            # parse_statement() swallowed the whole END line and lost the
            # label, so a ``goto 1`` reached no label at all.
            if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                _save = self.pos
                _lab = int(self.advance().value)
                if self.peek().kind == TokenKind.KEYWORD and \
                        self.peek().value.upper() in ("END", "ENDASSOCIATE"):
                    end_label = _lab
                    self.pos = _save
                    self.advance()  # the label
                    continue
                self.pos = _save
            if tok.kind == TokenKind.KEYWORD:
                kw = tok.value.upper()
                if kw == "ENDASSOCIATE":
                    self.advance()
                    self.skip_to_eol()
                    self._pop_open_construct("ASSOCIATE")
                    break
                if kw == "END":
                    save = self.pos
                    self.advance()
                    if self.match(TokenKind.KEYWORD, "ASSOCIATE"):
                        self.advance()
                        self.skip_to_eol()
                        self._pop_open_construct("ASSOCIATE")
                        break
                    # Bare END — the enclosing unit's; leave it unconsumed.
                    self.pos = save
                    break
            _bl, _cn, stmt = self._parse_body_stmt()
            if stmt is not None:
                self._attach_label(stmt, _bl)
                self._attach_construct_name(stmt, _cn)
                if isinstance(stmt, (list, tuple)):
                    stmts.extend(stmt)
                else:
                    stmts.append(stmt)
            else:
                self.skip_to_eol()
        node = AssociateConstruct()
        node.associations = associations
        node.body = stmts
        node.end_label = end_label
        return node

    def _selector_was_parenthesized(self, start: int, target: Any) -> bool:
        """Whether the expression starting at token *start* was ``( expr )``.

        Both parentheses must still be visible in the token stream — the
        opening one AT *start* and a closing one that follows the parsed
        expression — so a selector like ``(a) + (b)`` (which parses as a
        ``BinaryOp`` and merely begins with a paren) is not reported.  The
        whole group must also END the selector: the token after the closing
        paren is the association separator (``,`` or ``)``), never an operand
        that would make the group a subexpression.
        """
        toks = self.tokens
        if start >= len(toks):
            return False
        t = toks[start]
        if not (t.kind == TokenKind.DELIMITER and t.value == "("):
            return False
        # The closing paren of the group: the last token the selector
        # consumed, whose successor is the separator.
        if self.pos <= 0 or self.pos >= len(toks):
            return False
        prev = toks[self.pos - 1]
        if not (prev.kind == TokenKind.DELIMITER and prev.value == ")"):
            return False
        nxt = toks[self.pos]
        return nxt.kind == TokenKind.DELIMITER and nxt.value in (",", ")")

    def parse_block_construct(self) -> BlockConstruct:
        """Parse a Fortran BLOCK ... END BLOCK construct.

        A BLOCK construct introduces a new scoping unit (F2008 8.1.4); its
        local declarations are block-scoped in Fortran but ALForce flattens
        them into the enclosing body (the existing COMMON/DO/IF handling has
        no block scoping either).  Return a single ``BlockConstruct`` node so
        ``parse_statement`` keeps its one-statement → one-node contract —
        the AST→HIR bridge expands the node's body into the enclosing body,
        which reaches ast_to_hir / symbol collection from ANY construct body
        (program, IF/ELSEIF/ELSE, DO, SELECT, WHERE, FORALL).  Returning a
        bare statement list instead dropped BLOCK bodies inside every
        construct collector that only appends single nodes, leaving empty
        IF/DO bodies (MYSTRAN LK1/L1A/LOADC.f03: EIG_PARAMS(:)%STATSUB_REF).
        """
        self.advance()  # consume BLOCK
        self._push_open_construct("BLOCK")
        stmts: List[ASTNode] = []
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            # END BLOCK (optionally labeled / with a construct name) ends the
            # block; a bare END also terminates it in implied-program mode.
            if self.peek().kind == TokenKind.KEYWORD \
                    and self.peek().value.upper() == "END":
                save = self.pos
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD \
                        and self.peek().value.upper() == "BLOCK":
                    self.advance()
                    self.skip_to_eol()
                    self._pop_open_construct("BLOCK")
                    break
                self.pos = save
                # A bare END here is an error in valid Fortran; stop parsing
                # the block and let the outer loop handle it.
                break
            _bl, _cn, stmt = self._parse_body_stmt()
            if stmt is not None:
                self._attach_label(stmt, _bl)
                self._attach_construct_name(stmt, _cn)
                if isinstance(stmt, (list, tuple)):
                    stmts.extend(stmt)
                else:
                    stmts.append(stmt)
            else:
                self.skip_to_eol()
        block = BlockConstruct()
        block.body = stmts
        return block

    def _parse_forall_indices(self) -> tuple:
        """Parse FORALL index triplets and the optional mask expression."""
        indices = []
        mask = None
        while not (self.peek().kind == TokenKind.DELIMITER
                   and self.peek().value == ")"):
            if self.peek().kind != TokenKind.IDENTIFIER:
                break
            saved_pos = self.pos
            var_name = self.advance().value
            if not self.match(TokenKind.OPERATOR, "="):
                self.pos = saved_pos
                break
            self.advance()  # consume =
            start = self.parse_expression()
            if not self.match(TokenKind.DELIMITER, ":"):
                # Not a triplet — restore and treat the rest as mask.
                self.pos = saved_pos
                break
            self.advance()  # consume :
            end = self.parse_expression()
            step = None
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
                step = self.parse_expression()
            indices.append((var_name, start, end, step))
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            break  # no more indices, expect ')' next
        # If we haven't hit ')', the remaining is the mask expression.
        if not (self.peek().kind == TokenKind.DELIMITER
                and self.peek().value == ")"):
            mask = self.parse_expression()
        return indices, mask

    def _parse_forall_body(self, indices: Any, mask: Any) -> ASTNode:
        """Parse a FORALL construct body until ``END FORALL``."""
        self.advance()  # consume EOL
        self._push_open_construct("FORALL")
        node = ForallConstruct(indices=indices, mask=mask)

        # Same liveness obligation as SELECT: the fall-through below can leave
        # the cursor put (see _require_progress).
        _iter = -1
        while self.peek().kind != TokenKind.EOF:
            self._require_progress(_iter)
            _iter = self.pos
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
                        self._pop_open_construct("FORALL")
                        break
                    else:
                        self.pos = saved  # not END FORALL, restore

            # Parse a regular statement
            _bl, _cn, stmt = self._parse_body_stmt()
            if stmt:
                self._attach_label(stmt, _bl)
                self._attach_construct_name(stmt, _cn)
                node.body.append(stmt)

        return node

    def parse_do(self) -> ASTNode:
        """Parse DO loop."""
        self.advance()  # DO

        # Optional statement label: DO label [loop-control]
        if self.peek().kind == TokenKind.INTEGER_LIT:
            label = int(self.advance().value)
        else:
            label = 0

        # `loop-control` may start with a comma (F2018 R820: "[,] do-variable
        # = ..." / "[,] WHILE (...)"), e.g. "DO 5, I = 1, N" and
        # "DO 5, WHILE (L)".  gfortran's matcher likewise reads the statement
        # label and then an optional comma before the loop control.
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()

        if self.match(TokenKind.KEYWORD, "WHILE"):
            return self._parse_do_while(label)

        if self._at_do_concurrent():
            return self._parse_do_concurrent(label)

        # DO label var = start, end [, step]
        # Accept a keyword token as the loop variable when followed by '=',
        # e.g. "DO 510 TYPE = 1,NNAME" where TYPE is a lexed keyword.
        # Guard on the '=' lookahead so infinite-DO forms like
        # "DO 510 CONTINUE" still fall through to the no-variable path.
        if (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and self._peek_next_kind() == TokenKind.OPERATOR):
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

    def _at_do_concurrent(self) -> bool:
        """Is the cursor on the CONCURRENT keyword of a ``DO CONCURRENT``?

        ``CONCURRENT`` (F2018 R1123) is not a reserved word — Fortran has none
        — and is not in ``FORTRAN_KEYWORDS``, so it arrives as an IDENTIFIER
        and this is a spelling test, not a token-kind test.  The construct is
        unambiguous anyway: loop-control is ``do-variable = ...`` and a
        do-variable is a *name*, so the one thing that can never follow a name
        after DO is '(' — the '(' in the lookahead is what separates the
        construct from a counted loop whose variable happens to be named
        CONCURRENT.
        """
        return (self.peek().kind == TokenKind.IDENTIFIER
                and self.peek().value.upper() == "CONCURRENT"
                and self._peek_next_value() == "(")

    def _parse_do_concurrent(self, label: int = 0) -> ASTNode:
        """Parse ``DO CONCURRENT`` (F2018 R1123) into a sequential DoLoop.

        F2018 11.1.7.5 defines the construct by the freedom it leaves the
        implementation — the iterations "may be executed in any order,
        including concurrently" — and its restrictions exist precisely to
        reject the programs for which that order is observable (a variable
        assigned in one iteration may not be referenced in another).  Index
        order is therefore one *legal* execution of the construct and the
        only one a serial target can offer, so the construct is lowered into
        the same ``DoLoop`` an ordinary counted DO produces and shares its
        parsing, lowering and emission.  gfortran does the same thing without
        -fopenmp, and it emits the index values in index order (a body of
        ``print *, i`` under ``do concurrent (i = 1:5)`` prints 1..5).

        Known divergence from the standard: F2018 makes the index-name a
        construct entity, so the enclosing variable of the same name keeps
        its value (gfortran agrees — ``DO CONCURRENT (i = 1:5)`` followed by
        ``print *, i`` prints the value from before the loop, where a plain
        ``DO`` leaves the terminating value).  Reproducing that needs a
        shadowed loop-local variable, which no test here observes; see
        ``_emit_forall`` for the shape this repo already uses when it does
        matter (FORALL's index is a construct entity too, and it is declared
        in the for-init so C++ name lookup shadows the outer variable).

        What is genuinely different from a counted DO is the header and the
        trailing locality-specs, which is all this method parses.  A header
        with several concurrent-controls becomes a NEST of ``DoLoop``s in the
        order written and a mask-expr becomes a guard on the innermost body
        (see the comment on the control list below); both describe the same
        iteration space the counted nest does.  Forms whose semantics are
        *not* those of that nest — an inline integer-type-spec, LOCAL/
        LOCAL_INIT locality — are still refused with an E012 diagnostic
        rather than lowered into a loop that runs but computes something
        else (AGENTS.md invariant 8).
        """
        concurrent_tok = self.advance()  # CONCURRENT
        self.expect(TokenKind.DELIMITER, "(")

        # A concurrent-header may open with an integer-type-spec
        # ("( INTEGER :: i = 1:n )"), which declares the index inline.  That
        # is separate machinery; refuse it instead of letting the '::' be
        # mis-read as an index name.
        if self.peek().kind == TokenKind.KEYWORD \
                and self.peek().value.upper() == "INTEGER":
            self._reject_do_concurrent(
                concurrent_tok, "header: an integer-type-spec declares the "
                                "index inline")

        # The concurrent-control-list: one or more
        #   index-name = concurrent-limit : concurrent-limit [ : concurrent-step]
        # A keyword token is accepted as the index name for the same reason
        # parse_do accepts one as the do-variable: "TYPE" and friends lex as
        # keywords but are legal names.
        #
        # F2018 R1125 lets the list hold several controls, and R1124 lets a
        # scalar-logical mask-expr follow the list.  Both describe the SAME
        # iteration space as the nest of counted loops they spell out — the
        # controls are the do-variables of that nest, in the order written
        # (R1125's "concurrent-control ... concurrent-control" reads left to
        # right as outer to inner, which is what gfortran's own serial
        # lowering produces), and the mask selects which iterations of that
        # space execute.  Iteration order is unobservable by construction
        # (11.1.7.5), index order is one legal order, so the nest is the
        # lowering; the mask becomes a guard on the innermost body.
        controls: list = []
        mask = None
        while True:
            if self._concurrent_control_ahead():
                var_name = self.advance().value
                self.expect(TokenKind.OPERATOR, "=")
                start = self.parse_expression()
                self.expect(TokenKind.DELIMITER, ":")
                end = self.parse_expression()
                step = None
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    step = self.parse_expression()
                controls.append((var_name, start, end, step))
            elif controls:
                # R1124: the mask-expr is the last item and only ever
                # follows a control, so reaching it here means the header
                # was well-formed up to now.
                mask = self.parse_expression()
            else:
                self._reject_do_concurrent(
                    concurrent_tok,
                    f"header: expected an index name, got "
                    f"'{self.peek().value}'")
            if not self.match(TokenKind.DELIMITER, ","):
                break
            self.advance()
        self.expect(TokenKind.DELIMITER, ")")

        self._parse_do_concurrent_locality_specs()

        body: list = []
        self._parse_do_body(body, label)
        # The mask is a predicate on the whole iteration: an iteration whose
        # mask is false does not execute the body, and in the nest that means
        # the innermost loop skips it.  Guarding the innermost body with the
        # mask itself (rather than negating it into a `cycle`) keeps CYCLE
        # inside the body pointing at the loop the source's own `end do`
        # closes.
        if mask is not None:
            body = [IfBlock(condition=mask, then_body=body)]
        # Innermost first, then wrap outward: the label of a labeled DO
        # terminates the loop the source's END DO belongs to, which is the
        # innermost one.
        for idx in range(len(controls) - 1, -1, -1):
            var_name, start, end, step = controls[idx]
            body = [DoLoop(var_name=var_name, start=start, end=end, step=step,
                           label=label if idx == len(controls) - 1 else 0,
                           body=body)]
        return body[0]

    def _concurrent_control_ahead(self) -> bool:
        """Is the cursor on ``index-name =`` (a concurrent-control)?

        A concurrent-control begins with a name and an ``=``; the mask-expr
        that may follow can also begin with a name (``do concurrent (i=1:n,
        flag)``) but never with ``name =`` — ``=`` is assignment, which is
        not an expression.  So the two are separated by the lookahead alone.
        """
        if self.peek().kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return False
        return (self._peek_next_kind() == TokenKind.OPERATOR
                and self._peek_next_value() == "=")

    def _parse_do_concurrent_locality_specs(self) -> None:
        """Consume the optional locality-spec-list following the header.

        ``SHARED (name-list)`` and ``DEFAULT(NONE)`` are consumed and dropped,
        because neither has any content in a sequential lowering: SHARED says
        the entity is the one outside the construct — exactly what a
        sequential loop uses — and DEFAULT(NONE) is a *constraint* (every
        variable referenced in the body must appear in some locality-spec),
        already checked by the reference compiler, with no runtime effect.

        ``LOCAL`` is refused: it makes the name a *different* entity in each
        iteration and undefined at the start of each one, which a sequential
        loop over the outer variable does not reproduce.

        ``LOCAL_INIT`` IS accepted and consumed: it makes the name a local
        initialized, at the start of EVERY iteration, from the outer entity of
        the same name — and the name's value after the construct is undefined
        (F2018 11.1.7.5).  A sequential loop that keeps using the outer
        variable therefore computes the same body in every iteration (the
        initial value is the outer value, which the body has not yet changed
        at that point), and the only difference is the after-construct value,
        which the standard leaves undefined.
        """
        while True:
            tok = self.peek()
            # The header of a one-liner ends at the ';' statement separator,
            # which is a DELIMITER here, not an EOL token (cf. ``skip_eol``).
            if tok.kind in (TokenKind.EOL, TokenKind.EOF) \
                    or (tok.kind == TokenKind.DELIMITER and tok.value == ";"):
                return
            spec = tok.value.upper()
            if spec == "LOCAL":
                self._reject_do_concurrent(tok, f"locality-spec {spec}")
            if spec not in ("SHARED", "DEFAULT", "LOCAL_INIT"):
                self._reject_do_concurrent(
                    tok, f"locality-spec list: unrecognised specifier "
                         f"'{tok.value}'")
            self.advance()
            self.expect(TokenKind.DELIMITER, "(")
            if spec == "DEFAULT":
                if self.peek().value.upper() != "NONE":
                    self._reject_do_concurrent(
                        self.peek(),
                        f"locality-spec DEFAULT({self.peek().value})")
                self.advance()
            else:
                while True:
                    if self.peek().kind not in (TokenKind.IDENTIFIER,
                                                TokenKind.KEYWORD):
                        self._reject_do_concurrent(
                            self.peek(),
                            f"locality-spec SHARED: expected a variable name, "
                            f"got '{self.peek().value}'")
                    self.advance()
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        continue
                    break
            self.expect(TokenKind.DELIMITER, ")")
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            return

    def _reject_do_concurrent(self, tok: Token, reason: str) -> None:
        """Report a DO CONCURRENT form this transpiler does not lower.

        Emits E012 (unsupported syntax construct) *and* raises ``ParseError``:
        the E012 makes step6_transpile fail the file instead of emitting a
        unit built from a mis-parsed header, and the raise keeps the parser
        from continuing inside a construct it does not understand.
        """
        msg = f"unsupported DO CONCURRENT {reason}"
        self._emit_parse_unsupported(msg, tok)
        raise ParseError(msg, tok)

    def _parse_do_while(self, label: int = 0) -> DoLoop:
        """Parse ``DO [label] WHILE (condition)`` into a DoLoop."""
        self.advance()  # WHILE
        self.expect(TokenKind.DELIMITER, "(")
        condition = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")
        loop = DoLoop(is_do_while=True, while_condition=condition, label=label)
        self._parse_do_body(loop.body, label)
        return loop

    def parse_goto(self) -> ASTNode:
        """Parse GOTO statement."""
        self.advance()  # GOTO or GO

        if self.match(TokenKind.KEYWORD, "TO"):
            self.advance()  # GO TO

        # Computed GOTO: GOTO (l1, l2, ...) expr
        if self.match(TokenKind.DELIMITER, "("):
            labels = self._parse_goto_label_list()
            # Consume the expression after )
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
            # F2018 11.1.8.2: the selector is a scalar INTEGER EXPRESSION,
            # not merely a name.  Parsing one token and returning produced
            # ``Identifier(name='ABS')`` for ``ABS( MODE )`` and left
            # ``( MODE )`` in the stream, so the reference resolved as a
            # VARIABLE named ``abs``:
            #   error[H007]: references variable 'abs' which resolves to no
            #   symbol ... [FAIL] slatm1.cpp — no .cpp produced
            # LAPACK's MATGEN generators all select a path that way
            # (GO TO ( 10, 30, ... )ABS( MODE )), so the whole family failed.
            # The general expression parser already handles every legal
            # form — a bare name (Identifier), an integer literal (Literal),
            # a call, and arithmetic — so there is no reason to special-case.
            selector = self.parse_expression()
            return ComputedGoto(labels=labels, expression=selector)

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

    def _parse_goto_label_list(self) -> list:
        """Parse a ``(l1, l2, ...)`` label list after GOTO/GO TO; returns ints."""
        labels: List[int] = []
        if not self.match(TokenKind.DELIMITER, "("):
            return labels
        self.advance()
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.peek().kind == TokenKind.INTEGER_LIT:
                labels.append(int(self.advance().value))
            elif self.match(TokenKind.DELIMITER, ","):
                self.advance()
            else:
                break
        self.expect(TokenKind.DELIMITER, ")")
        return labels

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
        """Parse STOP statement.

        The stop-code (F2018 R1162) is a scalar-default-char-expr or a
        scalar-int-expr — an EXPRESSION, not a literal.  ``stop 1 + off`` picks
        a different exit code per assertion site, which is exactly how a test
        reports WHICH check failed, so keeping only a literal threw the
        distinction away and emitted ``STOP 1`` at every site.

        A character literal's stop-code is its VALUE — ``stop '"'`` carries
        the one-character message ``"`` and ``stop 'don''t'`` carries ``don't``
        (see :func:`char_token_value`) — so the token is converted by that
        rule, never by ``strip``.  Such a literal stays ``message``: the
        lowering emits it as a C string, not as an arithmetic operand.

        The two forms are separated by what the expression PARSES to, not by
        lookahead: a plain integer or character literal is a code a lowering
        can print directly, and anything else (arithmetic, a reference) is a
        value the caller has to evaluate.
        """
        self.advance()
        if self.peek().kind in (TokenKind.EOL, TokenKind.EOF):
            return Stop()
        code_expr = self.parse_expression()
        if isinstance(code_expr, Literal):
            _lt = (code_expr.lit_type or "").upper()
            if _lt in ("INTEGER", "CHARACTER", "STRING"):
                stop = Stop(message=char_token_value(code_expr.value)
                            if _lt != "INTEGER" else str(code_expr.value))
                self._bind_native_expression_slot(code_expr, stop, "message")
                return stop
        return Stop(code_expr=code_expr)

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

        if kw in ("PRINT", "TYPE"):
            # ``TYPE fmt [, item ...]`` (F2018 12.6.2) is PRINT without a
            # unit: the same format-operand shapes (``*``, a label, a
            # character literal, a name) followed by the same output list, so
            # it takes the same parser.  Left unhandled, the statement kept
            # only its ``io_type`` and every item was dropped — and the
            # FORMAT LABEL ``type 10, 'x'`` then also claimed statement label
            # 10, colliding with the ``10 format (A11)`` it names (measured:
            # gap_dg_dec_type_print, "duplicate label 'label_10'").
            self._parse_print_stmt(io)
        elif kw == "INQUIRE":
            self._parse_inquire_stmt(io)
        elif kw in ("READ", "WRITE"):
            self._parse_read_write_stmt(io)
        elif kw in ("OPEN", "CLOSE"):
            self._parse_open_close_stmt(io)
        elif kw in ("REWIND", "BACKSPACE", "ENDFILE"):
            self._parse_file_position_stmt(io)

        return io

    def _parse_print_stmt(self, io: IoStatement) -> IoStatement:
        """Parse a PRINT statement's format and I/O list into ``io``."""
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
            fmt_tok = self.advance()
            fmt_name = fmt_tok.value.lower() if fmt_tok.kind == TokenKind.KEYWORD else fmt_tok.value
            if self.match(TokenKind.DELIMITER, "("):
                # Function call as format: print func(args), items
                self.pos = save_pos
                expr = self.parse_expression()
                io.fmt_expr = self._io_expr_to_dict(expr)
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
        return io

    def _parse_inquire_stmt(self, io: IoStatement) -> IoStatement:
        """Parse an INQUIRE statement's specifiers into ``io``."""
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            # First argument: unit number (bare integer, no unit=)
            if self.peek().kind == TokenKind.INTEGER_LIT:
                io.unit = self._parse_positional_unit(io)
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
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
                        io.unit = self._parse_positional_unit(io)
                    else:
                        self.advance()
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    self.advance()
            self.expect(TokenKind.DELIMITER, ")")
            if io.iolength_expr is not None:
                # The IOLENGTH statement's own output-item-list (R1216).  It
                # is the list the reported length is the sum over.
                io.io_list = self._parse_io_list()
        return io

    def _parse_read_write_stmt(self, io: IoStatement) -> IoStatement:
        """Parse a READ/WRITE statement's unit, format, and I/O list into ``io``."""
        internal_file = None
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            # Check for internal file write: write(char_var, fmt) items
            internal_file = self._parse_internal_file(io)
            self._parse_read_write_specifiers(io, internal_file)
            if internal_file is not None:
                io.internal_file = internal_file

        # Parse I/O list
        if self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            io.io_list = self._parse_io_list()
        return io

    def _parse_internal_file(self, io: IoStatement) -> Optional[ASTNode]:
        """Parse an internal-file unit expression (READ/WRITE (char_var, fmt)).

        Returns the parsed expression, or None when the parenthesized list
        does not start with an internal file.  The unit slot on ``io`` is
        filled from the expression so a following integer is treated as the
        format label, not the unit.
        """
        if not (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and
                not (self.pos + 1 < len(self.tokens) and
                     self.tokens[self.pos + 1].kind == TokenKind.OPERATOR and
                     self.tokens[self.pos + 1].value == "=")):
            return None
        expr = self.parse_expression()
        internal_file = expr
        if expr is None:
            # No expression could be parsed; leave the unit slot unset and
            # let the specifier parser report/handle it.
            pass
        elif isinstance(expr, Identifier):
            io.unit = expr.name
        elif isinstance(expr, Literal):
            io.unit = expr.value
        elif hasattr(expr, 'name'):
            # Substring/array-element internal file: the unit slot is occupied,
            # so a following integer specifier is the format label, not the unit.
            io.unit = expr.name
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()  # skip ,
        return internal_file

    def _io_format_expr_continues(self) -> bool:
        """True when the FMT= operand at the cursor continues as an EXPRESSION.

        F2018 R1211 makes the format operand a ``default-char-expr`` (R1209),
        not one token: ``read(str,'(I'//trim(digits)//')',iostat=ierr) ival``
        builds the format by concatenation.  Only the two continuations that
        can follow a format operand are tested — ``//`` (the expression goes
        on) and ``(`` (a CHAR function call such as ``fmt(n)``) — so a
        specifier keyword, a comma or the closing ``)`` answers False and the
        single-token path below stays in charge.

        ``fmt(`` is unambiguous here: a bare array element as a format is
        still a scalar-default-char-expr, and parsing it as an expression is
        exactly what it needs (the same reason INQUIRE's specifier values
        already do this).
        """
        if self.pos + 1 >= len(self.tokens):
            return False
        nxt = self.tokens[self.pos + 1]
        if nxt.kind == TokenKind.OPERATOR:
            return nxt.value == "//"
        return nxt.kind == TokenKind.DELIMITER and nxt.value == "("

    def _set_format_operand(self, io: IoStatement) -> None:
        """Consume ONE format operand, whole.

        A literal or a bare name is stored as it always was; a real
        expression is parsed to its end and recorded in ``io.fmt_expr``,
        mirroring ``_parse_print_stmt``.  Consuming only the first token
        instead left the rest of the expression to be read as FURTHER
        SPECIFIERS, and the ``while not match(DELIMITER, ")")`` /
        ``expect(")")`` that bounds this loop stopped at the ``)`` INSIDE the
        expression — so the specifier list ended there and the text after it,
        including ``iostat=`` and the whole input item list, was never parsed
        (016-json-fortran ``json_string_utilities.F90``: ``read(str,
        '(I'//trim(digits)//')',iostat=ierr) ival`` emitted
        ``f2c::sscanf(str, digits_)`` — the format degraded to a bare name and
        ``ival``/``ierr`` were never written).

        ``io.fmt`` records "*" for an expression operand: the statement is
        still formatted, but its format is not literal text, and ``fmt`` is
        the field that carries literal text or a plain name
        (``io_hir._resolve_io_fmt`` reads it that way).
        """
        if self._io_format_expr_continues():
            io.fmt_expr = self._io_expr_to_dict(self.parse_expression())
            io.fmt = "*"
            return
        io.fmt = self.advance().value

    def _parse_read_write_specifiers(self, io: IoStatement,
                                     internal_file: Optional[ASTNode]) -> None:
        """Parse the parenthesized specifier list of a READ/WRITE into ``io``."""
        # Parse specifiers
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                io.fmt = "*"
                if io.unit is None:
                    io.unit = "*"   # mark unit as handled (default = 6)
                self.advance()
            elif self.peek().kind == TokenKind.INTEGER_LIT:
                value = self._parse_positional_unit(io) if io.unit is None \
                    else int(self.advance().value)
                if io.unit is None:
                    io.unit = value
                else:
                    io.fmt_label = value
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                saved_pos = self.pos
                ident_value = self.advance().value
                spec = ident_value.upper()
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()
                    self._parse_io_specifier_value(io, spec)
                elif ident_value.lower() in self._namelist_groups:
                    # F77-style namelist group: write(unit, groupname), and
                    # the INTERNAL-file spelling ``read(char_var, group)``
                    # (F2018 R1211: the second operand is a
                    # namelist-group-name whenever it names one).  Checked
                    # BEFORE the internal-file format branch, which otherwise
                    # claimed the group name as a format operand and emitted
                    # ``f2c::sscanf(str, group)`` — a syntax error at the
                    # call site (measured: gap_dg_namelist_56).
                    io.nml_group = ident_value
                elif internal_file is not None:
                    # Second bare identifier = the format operand.
                    self.pos = saved_pos
                    self._set_format_operand(io)
                else:
                    # Positional format variable — but a bare name may be only
                    # the FIRST token of a char-expr format.
                    self.pos = saved_pos
                    self._set_format_operand(io)
            elif self.peek().kind == TokenKind.STRING_LIT:
                self._set_format_operand(io)
            elif self.match(TokenKind.DELIMITER, ","):
                self.advance()
            else:
                self.advance()
        self.expect(TokenKind.DELIMITER, ")")

    def _parse_open_close_stmt(self, io: IoStatement) -> IoStatement:
        """Parse OPEN/CLOSE statement specifiers into ``io``."""
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    io.unit = self._parse_positional_unit(io)
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    saved = self.pos
                    name = self.advance().value
                    if self.match(TokenKind.OPERATOR, "="):
                        self.advance()
                        self._parse_io_specifier_value(io, name.upper())
                    else:
                        # Bare name without = is the unit value — parse the
                        # FULL expression (variable, array element, function
                        # call), never just the bare name: OPEN(SCR(1), ...)
                        # must keep its subscript.  The [UNIT=] unit slot is
                        # a file-unit-number, a scalar-int-expr (F2018
                        # R1209) — any expression is legal here.
                        self.pos = saved
                        expr = self.parse_expression()
                        if expr is not None:
                            self._bind_native_expression_slot(expr, io, "unit")
                        io.unit = self._io_expr_to_dict(expr)
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                elif io.unit is None:
                    # A unit operand may START with an operator — ``OPEN
                    # (-10, FILE=...)`` is one scalar-int-expr, not a stray
                    # sign token to discard (discarding it opened unit +10).
                    expr = self.parse_expression()
                    if expr is not None:
                        self._bind_native_expression_slot(expr, io, "unit")
                    io.unit = self._io_expr_to_dict(expr)
                else:
                    self.advance()
            self.expect(TokenKind.DELIMITER, ")")
        return io

    def _parse_file_position_stmt(self, io: IoStatement) -> IoStatement:
        """Parse a REWIND/BACKSPACE/ENDFILE statement unit into ``io``."""
        # REWIND unit / REWIND(unit) / REWIND(unit=expr).  The unit is a
        # file-unit-number, a scalar-int-expr (F2018 R908) — variable, array
        # element or function call — so the full expression must be kept:
        # REWIND(SCR(1)) must not lose its subscript.
        if self.peek().kind == TokenKind.INTEGER_LIT:
            io.unit = self._parse_positional_unit(io)
        elif self.match(TokenKind.DELIMITER, "("):
            self.advance()
            # First arg may be unit expression without 'unit='
            if self.peek().kind == TokenKind.INTEGER_LIT:
                io.unit = self._parse_positional_unit(io)
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                saved = self.pos
                name = self.advance().value
                if self.match(TokenKind.OPERATOR, "="):
                    # it's a specifier like unit=
                    self.advance()
                    self._parse_io_specifier_value(io, name.upper())
                else:
                    # it's a unit expression
                    self.pos = saved
                    expr = self.parse_expression()
                    if expr is not None:
                        self._bind_native_expression_slot(expr, io, "unit")
                    io.unit = self._io_expr_to_dict(expr)
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    if io.unit is None:
                        io.unit = self._parse_positional_unit(io)
                    else:
                        self.advance()
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    spec = self.advance().value.upper()
                    if self.match(TokenKind.OPERATOR, "="):
                        self.advance()
                        self._parse_io_specifier_value(io, spec)
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                elif io.unit is None:
                    # A unit operand may START with an operator — ``REWIND
                    # (-10)`` is one scalar-int-expr, not a stray sign token
                    # to discard (discarding it opened unit +10).
                    expr = self.parse_expression()
                    if expr is not None:
                        self._bind_native_expression_slot(expr, io, "unit")
                    io.unit = self._io_expr_to_dict(expr)
                else:
                    self.advance()
            self.expect(TokenKind.DELIMITER, ")")
        elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            # Bare unit expression without parentheses: REWIND unit
            expr = self.parse_expression()
            if expr is not None:
                self._bind_native_expression_slot(expr, io, "unit")
            io.unit = self._io_expr_to_dict(expr)
        return io
    def _parse_positional_unit(self, io: IoStatement) -> Any:
        """Parse a positional unit operand (no ``UNIT=`` keyword).

        The unit is a scalar-int-expr (F2018 R1209), not one token: taking
        only the leading INTEGER_LIT dropped the rest of the expression, so
        ``OPEN(100+i, STATUS='SCRATCH')`` opened unit ``i`` (the ``+i`` was
        consumed as further specifiers) and ``WRITE (2_8*int(...)+9_8, ...)``
        emitted unit ``28``.  A value that continues as an expression is
        parsed whole, through the same expression authority as every other
        operand.  A plain literal loses its KIND suffix (``2_8`` is 2).
        """
        saved = self.pos
        tok = self.advance()
        nxt = self.peek() if self.pos < len(self.tokens) else None
        if nxt is not None and nxt.kind == TokenKind.OPERATOR \
                and nxt.value not in (",", ")"):
            self.pos = saved
            expr = self.parse_expression()
            if expr is not None:
                self._bind_native_expression_slot(expr, io, "unit")
            return self._io_expr_to_dict(expr)
        from src.ast_nodes import split_literal_kind_suffix
        return int(split_literal_kind_suffix(tok.value)[0])

    def _io_expr_to_dict(self, expr: Any) -> Any:
        """The dict form of an I/O statement's specifier expression.

        An ``IoStatement`` stores its specifier expressions (UNIT=, REC=,
        POS=, the internal file, ...) as the DICTS the HIR bridge reads, not
        as AST nodes — the node's declared field types are plain data.  So
        this is a serialization, and the shape of an AST node's serialization
        is stated ONCE, in ``ast_nodes.ast_node_to_dict``, beside the classes
        it describes.

        It used to be a hand-written per-node copy, and the copy went stale
        exactly as a copy does: its ``Literal`` arm carried
        ``value``/``lit_type``/``raw`` and dropped ``kind``, so every KIND
        suffix inside an I/O specifier was lost.  Measured:
        ``write(2_8*int(huge(0_4),kind=8)+9_8, ...)`` lost both ``0_4`` and
        its own default kind, so under ``-i8`` the unit number was computed
        in 8 bytes from ``huge(0)`` and never exceeded the unit table.
        """
        from src.ast_nodes import ast_node_to_dict
        return ast_node_to_dict(expr)

    def _parse_io_specifier_value(self, io: IoStatement, spec: str) -> None:
        """Parse the value of an I/O specifier (OPEN, CLOSE, REWIND, etc.)."""
        spec_map = {
            "UNIT": "unit", "FMT": "fmt", "REC": "rec", "END": "end_label",
            "ERR": "err_label", "IOSTAT": "iostat_var", "FILE": "file",
            "IOMSG": "iomsg_var",
            "STATUS": "status", "ACCESS": "access", "FORM": "form",
            "RECL": "recl", "BLANK": "blank", "POSITION": "position",
            "ACTION": "action", "DELIM": "delim", "PAD": "pad",
            # SIGN= is a scalar-default-char-expr like DELIM=/PAD=
            # (F2018 R1209): 'PLUS', 'SUPPRESS' or the processor default.
            "SIGN": "sign",
            # DECIMAL= ('POINT'/'COMMA') is read on READ/WRITE and open on
            # OPEN — same char-expr shape (F2018 R1209/R1215).
            "DECIMAL": "decimal",
            "ADVANCE": "advance", "NML": "nml_group",
            "POS": "pos",
            # Non-advancing input's own specifiers: EOR= names the label
            # control transfers to at an end-of-record condition, and SIZE=
            # receives the number of characters transferred.  SIZE= is
            # distinct from the INQUIRE query of the same name
            # (``size_var``, assigned by _parse_inquire_specifier_value),
            # so it gets its own field.
            "EOR": "eor_label", "SIZE": "size_out_var",
        }
        attr = spec_map.get(spec, spec.lower())
        # The specifier value is genuinely heterogeneous — a stripped string
        # literal, an int, a bare-name string, a "*" marker, or an
        # Identifier dict — and is stored straight onto the io node via
        # setattr, so Any is the accurate annotation.
        val: Any
        if self.peek().kind == TokenKind.STRING_LIT:
            val = self.advance().value
            # Which specifiers keep their Fortran quotes is decided by the
            # CONSUMER's contract, and the two contracts genuinely differ:
            #
            # * FILE/NAME keep them to distinguish a string literal from a
            #   variable reference (unchanged).
            # * FMT keeps them because its consumer DECODES them —
            #   ``io_hir._resolve_fmt`` strips the outer pair and folds
            #   Fortran's doubled ``''`` into one ``'``.  Stripping here broke
            #   that precondition, so the doubled quotes were never folded and
            #   the format reached the runtime MANGLED: ``'( '' Matrix
            #   types:'' )'`` stayed ``( '' Matrix types:'' )``, whose bare
            #   ``r`` (in "ratios") the format parser read as a descriptor.
            #   The POSITIONAL form already keeps its quotes for exactly this
            #   reason (``io.fmt = self.advance().value``), so the two
            #   spellings of one program now agree.
            # * Everything else (STATUS/ACCESS/FORM/BLANK/POSITION/ACTION/
            #   DELIM/PAD/ADVANCE) is consumed as a bare keyword with no
            #   decoder downstream, so their quotes must still come off.
            #
            # ``strip("'\"")`` was also the wrong tool even for the bare
            # keywords: it removes every leading/trailing quote CHARACTER
            # rather than one outer pair, so a value legitimately ending in a
            # quote lost it.
            if attr not in ("file", "name", "fmt"):
                val = val[1:-1] if len(val) >= 2 and val[0] == val[-1] \
                    and val[0] in "'\"" else val
        elif self.peek().kind == TokenKind.INTEGER_LIT:
            # FMT=<int> is a FORMAT-statement label, never a format value.
            # A specifier's value may be a statement label (F2018 R1211), and
            # the position form — READ( NIN, 9984 ) — already records it in
            # ``fmt_label`` (see _parse_read_write_specifiers); Fortran makes
            # the two spellings the same program, so they must land in the
            # same field.  Storing the integer in ``fmt`` instead kept the
            # label NUMBER where a format string belongs — ``fmt`` is a str
            # and ``_resolve_fmt`` looks a label up in ``format_labels``
            # (keyed by int) — so the emitted call was:
            #     f2c::read(nin, 9984);        // sblat2.cpp:3267
            #   error: no matching function for call to 'read(f2c_i8&, int)'
            #   io.h: candidate: 'f2c::read(int, const char*)' (near match)
            # The internal-unit path hides this: its ``f2c::sscanf`` has a
            # Hollerith overload taking an int, which compiles and reads
            # garbage, so only the external-unit form fails loudly.
            if attr == "fmt":
                io.fmt_label = int(self.advance().value)
                return
            # An INTEGER-valued specifier is a scalar-int-expr (F2018 R1209),
            # not one token: ``RECL=10*4`` is a multiplication, and consuming
            # only the leading literal left the rest of the expression to be
            # read as FURTHER specifiers — the ``*`` and ``4`` were swallowed
            # and the RECL became 10 (measured: gap_dg_inquire_17's direct
            # record number was computed against a 10-byte record instead of
            # a 40-byte one).  A value that continues as an expression is
            # parsed whole.
            saved_pos = self.pos
            value_token = self.advance()
            _nxt = self.peek()
            if _nxt is not None and _nxt.kind == TokenKind.OPERATOR \
                    and _nxt.value not in (",", ")"):
                self.pos = saved_pos
                expr = self.parse_expression()
                if expr is not None:
                    self._bind_native_expression_slot(expr, io, attr)
                val = self._io_expr_to_dict(expr)
            else:
                # An INTEGER literal carries its KIND suffix in its own text
                # (``12345678901_8``), and Python's int() reads a ``_`` as a
                # DIGIT SEPARATOR — the value became the digits with the kind
                # appended.  The suffix is split off by the same authority the
                # expression path uses.
                from src.ast_nodes import split_literal_kind_suffix
                _txt, _ = split_literal_kind_suffix(
                    value_token.value)
                val = int(_txt)
        elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            saved_pos = self.pos
            name_token = self.advance()
            val = name_token.value.lower()
            # Check if identifier is followed by '(' (array subscript /
            # function call) or '%' (derived-type component): parse as a full
            # expression to preserve the designator.  A specifier value is an
            # expression (F2018 R1209 scalar-int-expr / scalar-default-char-expr),
            # so ``POS=r%ipos`` is ONE designator — taking only the leading name
            # dropped ``%ipos``, which then landed in the next positional slot
            # (``read(u, ipos).pos(r)``, 'ipos' undeclared).  The INQUIRE path
            # (_parse_inquire_spec_value) already keeps both.
            #
            # The same truncation loses a BINARY expression: ``RECL=size*8``
            # took the leading name and left ``*8`` unread, so OPEN opened the
            # file with recl=size and the statement stream desynchronised
            # (gap_dg_direct_io_12: 'size' undeclared).  Whether the value
            # continues is not a per-specifier question — it is the expression
            # grammar's, so it is asked of the one precedence table: an
            # operator with a precedence is an INFIX operator, and the value
            # is the whole expression.  A value that is only a bare name (the
            # keyword spellings ``STATUS=OLD`` / ``FORM=FORMATTED``) is
            # followed by ',' / ')' and stays on the paths below.
            _nxt = self.peek()
            if _nxt.kind == TokenKind.DELIMITER and _nxt.value in ("(", "%"):
                self.pos = saved_pos
                expr = self.parse_expression()
                if expr is not None:
                    self._bind_native_expression_slot(expr, io, attr)
                val = self._io_expr_to_dict(expr)
            elif (_nxt.kind == TokenKind.OPERATOR
                  and self._get_prec(_nxt.value) > 0):
                self.pos = saved_pos
                expr = self.parse_expression()
                if expr is not None:
                    self._bind_native_expression_slot(expr, io, attr)
                val = self._io_expr_to_dict(expr)
            elif self.peek().kind == TokenKind.OPERATOR \
                    and self.peek().value not in (",", ")"):
                # The value CONTINUES as an expression: a specifier is a
                # scalar-int-expr / scalar-default-char-expr (F2018 R1209),
                # and taking only the leading name dropped the rest of it —
                # `REC=np2+1` became `rec(np2)` and the `+1` was read as the
                # next specifier (measured: gap_dg_direct_io_10 read record 2
                # where the program names record 3).  Same rule the INTEGER
                # branch above states for `RECL=10*4`.
                self.pos = saved_pos
                expr = self.parse_expression()
                if expr is not None:
                    self._bind_native_expression_slot(expr, io, attr)
                val = self._io_expr_to_dict(expr)
            elif attr in _CHAR_EXPR_IO_SPECS:
                # char-expr specifiers (ACCESS=, FORM=, ACTION=, ... — F2018
                # R1209): a bare identifier is a VARIABLE reference, not a
                # string literal — record it as an expression so lowering
                # emits it unquoted (mirrors the INQUIRE FILE= handling in
                # _assign_inquire_spec).  Example: FORM=FORMAT must become
                # form(format), never form("format").
                val = {"__type__": "Identifier", "name": val}
        elif self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
            val = "*"
            self.advance()
        else:
            val = self.advance().value

        setattr(io, attr, val)

    def _parse_inquire_specifier_value(self, io: IoStatement, spec: str) -> None:
        """Parse the value of an INQUIRE specifier (may be variable references)."""
        token_kind, val, native_expression = self._parse_inquire_spec_value(spec)
        self._assign_inquire_spec(
            io, spec, token_kind, val, native_expression=native_expression)

    def _parse_inquire_spec_value(self, spec: str) -> tuple:
        """Parse one INQUIRE specifier value and retain its native expression."""
        token_kind = self.peek().kind
        # Same heterogeneous value shape as _parse_io_specifier_value (str /
        # int / Identifier dict), returned for _assign_inquire_spec to store.
        val: Any
        native_expression = None
        if token_kind == TokenKind.STRING_LIT:
            val = self.advance().value
            # For FILE/NAME, preserve Fortran quotes to distinguish string
            # literals from variable references.
            if spec.upper() not in ("FILE", "NAME"):
                val = val.strip("'\"")
        elif token_kind == TokenKind.INTEGER_LIT:
            val = int(self.advance().value)
        elif token_kind == TokenKind.OPERATOR \
                and self.peek().value in ("-", "+"):
            # A SIGNED value (``unit=-16``) is a scalar-int-expr, and the
            # sign is part of it — not a value of its own.  Consuming the one
            # token left ``io.unit = '-'``, which lowering rendered as
            # ``f2c::inquire(-)`` (measured: gap_dg_inquire_9).  Parsing the
            # whole expression keeps the sign and any designator behind it
            # (``unit=-n``), through the same expression path a parenthesized
            # or component value already takes.
            native_expression = self.parse_expression()
            val = self._io_expr_to_dict(native_expression)
        elif token_kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            saved_pos = self.pos
            name_token = self.advance()
            val = name_token.value.lower()
            # Check if identifier is followed by '(' (array subscript / call)
            # or '%' (derived-type component): parse as a full expression to
            # keep the designator.  INQUIRE(FILE=FILNAM(I), ...) must keep
            # (I), and INQUIRE(SIZE=x%filesize, ...) must keep %filesize —
            # falling back to the bare name drops either one.
            _nxt = self.peek()
            if (_nxt.kind == TokenKind.DELIMITER
                    and _nxt.value in ("(", "%")):
                self.pos = saved_pos
                native_expression = self.parse_expression()
                val = self._io_expr_to_dict(native_expression)
            elif _nxt.kind == TokenKind.OPERATOR and _nxt.value not in (",", ")"):
                # The value continues as an expression — same rule as the
                # READ/WRITE specifier path (see _parse_io_specifier_value):
                # INQUIRE(NEXTSCR=n+1) must keep the `+1`.
                self.pos = saved_pos
                native_expression = self.parse_expression()
                val = self._io_expr_to_dict(native_expression)
        elif token_kind == TokenKind.OPERATOR and self.peek().value == "*":
            val = "*"
            self.advance()
        else:
            val = self.advance().value
        return token_kind, val, native_expression

    def _assign_inquire_spec(self, io: IoStatement, spec: str, token_kind: TokenKind,
                             val: Any, *, native_expression: Any = None) -> None:
        """Map an INQUIRE spec to its IoStatement attribute and set it."""
        spec_map = {
            "UNIT": "unit", "FMT": "fmt", "END": "end_label",
            "ERR": "err_label", "IOSTAT": "iostat_var", "FILE": "file",
            "REC": "rec", "FORM": "form_var",
            # INQUIRE variable-returning specifiers.
            "NAME": "name_var", "EXIST": "exist_var", "OPENED": "opened_var",
            "NAMED": "named_var", "SEQUENTIAL": "sequential_var",
            "DIRECT": "direct_var", "NUMBER": "number_var",
            "ACCESS": "access_var", "BLANK": "blank_var",
            "RECL": "recl_var", "NEXTREC": "nextrec_var",
            "FORMATTED": "formatted_var",
            # POS=/SIZE= are INQUIRE queries returning INTEGERs.  They must
            # NOT fall through to the default ``spec.lower()``: for POS that
            # lands on ``io.pos``, which is the READ/WRITE stream-position
            # INPUT, so the query target was silently stored in an
            # input field (round-24 audit, F-8).
            "POS": "pos_var", "SIZE": "size_var",
            # Round-25 audit, F4/F6: the four CHARACTER-valued queries.  They
            # are listed here AND in ast_to_hir._io_inquire_specs — the two
            # lists had drifted, which is how they went missing end to end.
            "ACTION": "action_var", "POSITION": "position_var",
            "DELIM": "delim_var", "PAD": "pad_var",
            # Round-26 audit, R26-7: the remaining two CHARACTER queries.
            # FORMATTED was wired and UNFORMATTED/STREAM were not, so asking
            # for either produced no assignment at all.
            "UNFORMATTED": "unformatted_var", "STREAM": "stream_var",
            # IOLENGTH= is the one result specifier whose operand sits INSIDE
            # the parentheses and whose DATA LIST follows them (F2018 R1216:
            # ``INQUIRE (IOLENGTH = scalar-int-variable) output-item-list``).
            # Mapped here so the variable lands in a declared field instead of
            # the ``setattr(io, "iolength", ...)`` default, which no consumer
            # reads.
            "IOLENGTH": "iolength_expr",
        }
        attr = spec_map.get(spec, spec.lower())
        if native_expression is not None:
            self._bind_native_expression_slot(native_expression, io, attr)
        # FILE can be a literal string or a variable — distinguish by kind.
        if attr == "file":
            if isinstance(val, dict):
                # Full expression (array element, function call, ...): keep
                # the parsed expression dict as-is (AST→HIR converts it).
                setattr(io, attr, val)
            elif token_kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                # Variable reference: Identifier dict (no quotes in codegen).
                setattr(io, attr, {"__type__": "Identifier", "name": val})
            else:
                # String literal or other: plain string (quoted in codegen).
                setattr(io, attr, val)
        # INQUIRE variable specifiers: store as Identifier dict.
        elif attr in ("name_var", "exist_var", "opened_var", "named_var",
                      "sequential_var", "direct_var", "number_var",
                      "access_var", "blank_var", "recl_var", "nextrec_var",
                      "formatted_var", "form_var",
                      "unformatted_var", "stream_var"):
            if isinstance(val, str) and not val.startswith("'"):
                setattr(io, attr, {"__type__": "Identifier", "name": val})
            else:
                setattr(io, attr, val)
        else:
            setattr(io, attr, val)

    def _parse_io_list(self) -> list:
        """Parse I/O list items, including function calls and implied-DO."""
        # An item is an ImpliedDo node or any parsed expression node.
        items: List[Any] = []
        while (self.peek().kind not in (TokenKind.EOL, TokenKind.EOF)
               and not self.match(TokenKind.DELIMITER, ")")):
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

    def _skip_paren_block(self) -> None:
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
        if not self.match(TokenKind.DELIMITER, "("):
            return None
        from src.parser.expression_kernel import ExpressionKernel
        from src.parser.production_values import SyntaxNode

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

    def _parse_implied_do_body_item(self, saved_pos: int) -> Optional[Any]:
        """Parse one implied-DO body item; None restores and aborts.

        R770 makes an ``ac-value`` either an ``expr`` or a nested
        ``ac-implied-do``; the nested form is tried first at a ``(`` (a group
        there may be either), and everything else is an expression — so the
        ARRAY CONSTRUCTOR spellings ``[`` and ``(/`` start a body item just
        as a name or a literal does.  Leaving them out made
        ``[( [(i*j,i=1,j)], j=1,2)]`` — an implied-do whose body is itself an
        array constructor, a shape initialization_26 uses — unparseable: the
        body item failed, the whole ``(...)`` was retried as a parenthesised
        expression, and the control list's comma was then read as a stray
        argument (``Expected ')', got ','``).
        """
        if self.match(TokenKind.DELIMITER, "("):
            inner_pos = self.pos  # position of this item's own '('
            inner = self._try_parse_implied_do()
            if inner is not None:
                return inner
            # Not a nested implied-DO, so the group is an ordinary
            # parenthesized ac-value: a complex literal ``(re, im)``, or a
            # group the surrounding expression continues, e.g. ``(a+b)*c``.
            # Returning None here aborted the WHOLE implied-do attempt, so
            # ``[((i+1)*2, i=1,3)]`` was then retried as a parenthesised
            # expression and the control comma was read as a stray argument
            # ("Expected ')'") — dropping the unit.  Fall back to the general
            # expression, exactly as ``_parse_expression_list`` does for a
            # '(' -led element at its own level.
            self.pos = inner_pos
            expr = self.parse_expression()
            if expr is not None:
                return expr
            self.pos = saved_pos
            return None
        tok = self.peek()
        # An ac-value is an ``expr``, so a body item starts wherever an
        # EXPRESSION can start — not at an enumerated list of token kinds.
        # ``.TRUE.``/``.FALSE.`` lex as OPERATOR tokens, so enumerating the
        # kinds made ``(/ (.TRUE., i=1, n) /)`` (mapping_1) an unparseable body
        # item: the implied-do attempt aborted, the list was re-read as
        # parenthesized expressions and the control comma raised "Expected
        # ')'", dropping the enclosing unit.
        if self.match(TokenKind.OPERATOR, "-"):
            minus_pos = self.pos  # position of '-'
            self.advance()
            if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                    TokenKind.DOUBLE_LIT):
                lit = self.parse_literal()
                if isinstance(lit.value, str):
                    lit.value = "-" + lit.value
                else:
                    lit.value = -lit.value
                return lit
            # Unary minus before a non-literal expression (e.g. -A(J), -F(X),
            # -(A(J)+1)): rewind to '-' and parse the full prefix-unary
            # expression, which the expression parser handles natively.
            self.pos = minus_pos
            expr = self.parse_expression()
            if expr is not None:
                return expr
            self.pos = saved_pos
            return None
        if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                        TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                        TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT,
                        TokenKind.HOLLERITH, TokenKind.HEX_LIT,
                        TokenKind.OCTAL_LIT, TokenKind.BINARY_LIT) \
                or tok.kind == TokenKind.OPERATOR \
                or (tok.kind == TokenKind.DELIMITER and tok.value in ("[", "(/")):
            expr = self.parse_expression()
            if expr is not None:
                return expr
        self.pos = saved_pos
        return None

    def _parse_implied_do_control(self, body_items: List[Any]
                                  ) -> Optional[ImpliedDo]:
        """Parse ``var=start, end [, step]`` after the comma; None if not ctrl."""
        if not (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and self.pos + 1 < len(self.tokens)
                and self.tokens[self.pos + 1].kind == TokenKind.OPERATOR
                and self.tokens[self.pos + 1].value == "="):
            return None
        do_tok = self.advance()
        do_var = do_tok.value.lower() \
            if do_tok.kind == TokenKind.KEYWORD else do_tok.value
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
    # Expression parsing (Pratt precedence climbing) lives in _ExprMixin
    # (src/parser/_expr_mixin.py).  FortranParser inherits these methods:
    #   parse_expression(), parse_primary(), parse_literal(),
    #   _parse_expression_list(), _get_prec()
    # plus class variables _PREC, _LOGICAL_OPS, _CMP_OPS.


def _resolve_substring_bounds(tokens: List[Token]
                              ) -> Tuple[Optional[dict], Optional[dict]]:
    """Extract ``(start, end)`` for a ``start:end`` token list (end→start if absent)."""
    start_val = None
    end_val = None
    for i, t in enumerate(tokens):
        if t.kind == TokenKind.DELIMITER and t.value == ":":
            if i > 0:
                st = tokens[i - 1]
                if st.kind == TokenKind.INTEGER_LIT:
                    start_val = {"__type__": "Literal", "value": st.value,
                                 "lit_type": "INTEGER"}
                else:
                    start_val = {"__type__": "Identifier", "name": st.value}
            if i + 1 < len(tokens):
                et = tokens[i + 1]
                if et.kind == TokenKind.INTEGER_LIT:
                    end_val = {"__type__": "Literal", "value": et.value,
                               "lit_type": "INTEGER"}
                else:
                    end_val = {"__type__": "Identifier", "name": et.value}
            break
    if start_val is None:
        return None, None
    return start_val, end_val if end_val is not None else start_val


def _indices_from_tokens(tokens: List[Token]) -> list:
    """Convert balanced index tokens to a simple int/str index list."""
    # An index is an int when the token text is numeric, else the raw
    # symbolic name string — heterogeneous by design.
    indices: List[Any] = []
    current = ""
    for t in tokens:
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
    return indices


# The prefix-specs of a subroutine/function statement (F2018 R1527): they
# may precede the type-spec AND follow it, and their presence must not hide
# the FUNCTION keyword from any look-ahead.
_FUNC_PREFIX_WORDS = frozenset(("ELEMENTAL", "PURE", "RECURSIVE", "IMPURE"))

_TYPE_KEYWORDS = ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX",
                  "LOGICAL", "CHARACTER", "BYTE", "TYPE", "DOUBLECOMPLEX",
                  "CLASS")

# Declaration attributes that may appear between the type selector and the
# declared name without a ``::`` separator.  Used only to tell an
# attribute apart from the NAME in such an implicit-style declaration.
_IFACE_DECL_ATTRS = frozenset({
    "VALUE", "INTENT", "IN", "OUT", "INOUT", "OPTIONAL", "DIMENSION",
    "POINTER", "ALLOCATABLE", "TARGET", "CONTIGUOUS", "SAVE",
})

_IO_KEYWORDS = ("READ", "WRITE", "PRINT", "OPEN", "CLOSE", "REWIND",
                "BACKSPACE", "ENDFILE", "INQUIRE")

# ``_CHAR_EXPR_IO_SPECS`` is imported from src.io_specifiers (see the import
# block): it is the single authority for the specifiers whose value is a
# scalar-default-char-expr (F2018 R1209), shared with every other consumer.
# A local copy here was one of the hand-lists that drifted (round-27
# finding 4); tests/unit/test_io_specifier_authority.py fails if one returns.

# The attribute specification statements (F2018 R826): ``OPTIONAL :: a``,
# ``TARGET :: b``, ``ALLOCATABLE :: c`` and the rest of the attr-spec words.
# They declare the ATTRIBUTE, not a type, so they produce a declaration that
# carries only ``attributes`` — the entity keeps the type its own declaration
# (or the IMPLICIT rule) gives it.  ``SAVE``/``EXTERNAL``/``INTRINSIC``/
# ``DIMENSION``/``PARAMETER`` have their own statement parsers (they declare
# entities as well as attributes), so they are not in this list.
_ATTRIBUTE_STMT_WORDS = frozenset((
    "OPTIONAL", "ALLOCATABLE", "POINTER", "TARGET", "VALUE", "VOLATILE",
    "PROTECTED", "CONTIGUOUS", "ASYNCHRONOUS",
))

# Keyword → parser-method dispatch table for _parse_keyword_statement.
_KEYWORD_DISPATCH = {    "STRUCTURE": "parse_structure_block",
    "RECORD": "parse_record_declaration",
    "BLOCK": "parse_block_construct",
    "ASSOCIATE": "parse_associate_construct",
    "DIMENSION": "parse_dimension",
    "COMMON": "parse_common",  # returns list; callers must handle
    "ENTRY": "parse_entry",
    "NAMELIST": "parse_namelist",
    "PARAMETER": "parse_parameter",
    "IMPLICIT": "parse_implicit",
    "EXTERNAL": "parse_external",
    "PROCEDURE": "parse_procedure_decl",
    "INTRINSIC": "parse_intrinsic",
    "EQUIVALENCE": "parse_equivalence",
    "POINTER": "parse_pointer",
    "IF": "parse_if",
    "DO": "parse_do",
    "GOTO": "parse_goto",
    "GO": "parse_goto",
    "CALL": "parse_call",
    "RETURN": "parse_return",
    "STOP": "parse_stop",
    "PAUSE": "parse_pause",
    "ALLOCATE": "parse_allocate",
    "DEALLOCATE": "parse_deallocate",
    "NULLIFY": "parse_nullify",
    "FORMAT": "parse_format",
    "ASSIGN": "parse_assign",
    "USE": "parse_use",
    "WHERE": "parse_where",
    "FORALL": "parse_forall",
    "SELECT": "_parse_select",
    "WRITE": "parse_io",
    "READ": "parse_io",
}


_CONTAINS_TYPE_KEYWORDS = ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION",
                           "COMPLEX", "LOGICAL", "CHARACTER", "BYTE",
                           "DOUBLECOMPLEX", "CLASS", "TYPE")

# The binding-attr words of a type-bound procedure statement (F2018 R446).
# The list is closed and documented by the standard, so it is stated once
# here: ``_parse_type_bound_procedure`` uses it to tell an ATTRIBUTE from the
# binding NAME that follows the (optional) ``::`` separator.
_BINDING_ATTR_WORDS = frozenset((
    "PUBLIC", "PRIVATE", "DEFERRED", "NON_OVERRIDABLE", "NOPASS", "PASS",
))

#: The attribute words a declaration may carry (F2018 R802/R803).  An
#: interface-body declaration is scanned with this set to find where the
#: attribute list ends: the ``::`` separator is OPTIONAL, so the first word
#: outside this set is the first ENTITY, not a stray attribute.
_IFACE_DECL_ATTR_WORDS = frozenset((
    "ALLOCATABLE", "ASYNCHRONOUS", "BIND", "CONTIGUOUS", "DIMENSION",
    "EXTERNAL", "IN", "INOUT", "INTENT", "INTRINSIC", "NOPASS", "OPTIONAL",
    "OUT", "PARAMETER", "PASS", "POINTER", "PRIVATE", "PROTECTED", "PUBLIC",
    "SAVE", "TARGET", "VALUE", "VOLATILE",
))

#: The attribute words of a ``PROCEDURE(iface)`` declaration (F2018 R1514:
#: access-spec, the language-binding spec, INTENT, OPTIONAL, POINTER, SAVE).
#: The list is closed, and it is what tells an ATTRIBUTE from the first
#: ENTITY: the ``::`` separator is not required by every compiler that
#: accepts this statement (gfortran admits ``procedure(sub) x``), so a word
#: outside this set begins the declarator list.  Reading such a word as an
#: attribute left ``x`` with no declaration at all — it took the IMPLICIT
#: type of its first letter and the ABI bound it ``f2c_r4&`` where a
#: procedure dummy's slot holds a code address (measured:
#: gap_dg_proc_ptr_result_3's "invalid 'static_cast' from
#: 'f2c::scalar_ptr<f2c_c8>' to 'f2c_i4'").
_PROC_DECL_ATTR_WORDS = frozenset((
    "BIND", "INTENT", "OPTIONAL", "POINTER", "PRIVATE", "PROTECTED",
    "PUBLIC", "SAVE",
))

#: The keywords that open a ``declaration-type-spec`` (F2018 R702), i.e. the
#: ``proc-interface`` form R1502 admits in place of an interface NAME:
#: ``PROCEDURE(INTEGER)``, ``PROCEDURE(CHARACTER(LEN=5))``,
#: ``PROCEDURE(REAL(8))``.  Which of the two a parenthesized token is must be
#: decided here, in the parser, from the syntax alone — ``PROCEDURE(REAL)``
#: declares an implicit interface returning REAL even when a procedure named
#: REAL exists, because a type-spec keyword is not an identifier.
_PROC_TYPE_SPEC_KEYWORDS = frozenset((
    "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX",
    "DOUBLECOMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS", "BYTE",
))

# Keywords that start a statement (anything else is an assignment).
_ASSIGNMENT_KEYWORDS = frozenset((
    "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL",
    "CHARACTER", "BYTE", "DIMENSION", "COMMON", "PARAMETER", "IMPLICIT",
    "SAVE", "EXTERNAL", "INTRINSIC", "DATA", "EQUIVALENCE", "POINTER",
    "IF", "DO", "GOTO", "GO", "CALL", "RETURN", "STOP", "PAUSE",
    "CONTINUE", "CYCLE", "EXIT", "END", "PROGRAM", "SUBROUTINE",
    "FUNCTION", "MODULE", "READ", "WRITE", "PRINT",
    "OPEN", "CLOSE", "REWIND", "BACKSPACE", "ENDFILE", "INQUIRE",
    "FORMAT", "WHERE", "FORALL", "SELECT", "ALLOCATE", "DEALLOCATE",
    "NULLIFY", "ASSIGN", "ENTRY", "NAMELIST", "ELSE", "ELSEIF", "ENDIF",
    "ENDDO", "CASE", "CONTAINS", "USE", "INCLUDE", "TYPE", "CLASS",
    "DOUBLECOMPLEX", "STRUCTURE", "RECORD", "BLOCK", "PROCEDURE",
    "ASSOCIATE",
))

# Type keywords usable as array-assignment variable names (TYPE(1) = expr).
_TYPE_ASSIGNMENT_KEYWORDS = frozenset((
    "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL",
    "CHARACTER", "BYTE", "DOUBLECOMPLEX", "TYPE",
))


def _append_type_members(tdecl: Union[TypeDeclaration, StructureDeclaration],
                         mem_decl: Declaration,
                         is_pointer: bool = False,
                         native_expression_slots: list[NativeExpressionSlot] | None = None,
                         native_type_selector_slots: list[NativeTypeSelectorSlot] | None = None,
                         ) -> None:
    """Append TypeMember entries from a member declaration to *tdecl*.

    Both a TYPE block (``TypeDeclaration``) and a DEC STRUCTURE block
    (``StructureDeclaration``) carry a ``members`` list, and this helper is
    used for both — hence the union.
    """
    is_allocatable = "ALLOCATABLE" in getattr(mem_decl, "attributes", [])
    nopass = "NOPASS" in getattr(mem_decl, "attributes", [])
    # ``PASS(arg-name)`` (R742): which interface dummy receives the object.
    # Absent it, the first — the same rule a type-bound binding follows
    # (``hir.call_args.passed_object_dummy``).
    pass_arg = ""
    for _a in getattr(mem_decl, "attributes", []) or []:
        _t = str(_a).strip()
        if _t.upper().startswith("PASS(") and _t.endswith(")"):
            pass_arg = _t[len("PASS("):-1].strip().lower()
    declaration_dimension_slots: list[NativeExpressionSlot] = []
    declaration_dimension_slot_indices: list[int] = []
    if native_expression_slots is not None:
        for index, expression_slot in enumerate(native_expression_slots):
            if (expression_slot.owner is mem_decl
                    and expression_slot.field_key == "dimension"):
                declaration_dimension_slots.append(expression_slot)
                declaration_dimension_slot_indices.append(index)
    declaration_selector_slots: list[NativeTypeSelectorSlot] = []
    declaration_selector_slot_indices: list[int] = []
    if native_type_selector_slots is not None:
        for index, slot in enumerate(native_type_selector_slots):
            if slot.owner is mem_decl:
                declaration_selector_slots.append(slot)
                declaration_selector_slot_indices.append(index)
    members: list[TypeMember] = []
    for vi in getattr(mem_decl, "variables", []):
        member = TypeMember(
            name=vi.name,
            var_type=mem_decl.var_type,
            kind=mem_decl.kind,
            kind_name=mem_decl.kind_name,
            char_len=vi.char_len or mem_decl.length,
            # A CHARACTER length specifier that could not be folded at parse
            # time (a USE-imported named constant, or a LEN() inquiry) is
            # carried forward exactly like a module variable's — mirroring
            # ``Declaration.length_name`` / ``length_inquiry`` /
            # ``length_expr``.  Without it the member degrades to the
            # parse-time placeholder width and the struct layout silently
            # diverges from the native Fortran definition of the same type.
            length_name=(mem_decl.length_name or "").lower(),
            length_inquiry=bool(mem_decl.length_inquiry),
            length_expr=mem_decl.length_expr,
            dimension=list(vi.dimension) if vi.dimension else [],
            initial_value=vi.initial_value,
            is_pointer=is_pointer,
            is_allocatable=is_allocatable,
            is_polymorphic=bool(getattr(mem_decl, "is_polymorphic", False)),
            nopass=nopass,
            pass_arg=pass_arg,
        )
        tdecl.members.append(member)
        members.append(member)
        if native_expression_slots is not None:
            for index, expression_slot in enumerate(native_expression_slots):
                if (expression_slot.owner is vi
                        and expression_slot.field_key == "dimension"):
                    native_expression_slots[index] = replace(
                        expression_slot, owner=member)
    if declaration_dimension_slots and native_expression_slots is not None:
        for index in reversed(declaration_dimension_slot_indices):
            del native_expression_slots[index]
        native_expression_slots.extend(
            replace(slot, owner=member)
            for slot in declaration_dimension_slots
            for member in members
        )
    if declaration_selector_slots and native_type_selector_slots is not None:
        for index in reversed(declaration_selector_slot_indices):
            del native_type_selector_slots[index]
        native_type_selector_slots.extend(
            replace(slot, owner=member)
            for slot in declaration_selector_slots
            for member in members
        )


