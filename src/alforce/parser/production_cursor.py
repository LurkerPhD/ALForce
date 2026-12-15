"""Immutable token inputs for the shared parser production machine.

The AST-only input is suitable for the ordinary lexer/parser compatibility
surface.  The canonical input carries references back to the already-checked
source token DAG; it never reconstructs macro state or chooses a source arm.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypeAlias, cast

from alforce.hir.semantic_values import GuardID, SourceID
from alforce.hir.source_model import (
    SourceAlternativeID,
    SourceChoice,
    SourceItem,
    SourceToken,
    SourceTokenSlice,
    SourceTokenDAG,
)
from alforce.lexer.lexer import Token, TokenKind


@dataclass(frozen=True, slots=True)
class CanonicalLexicalToken:
    """Frozen lexer result for one token in the normalized source DAG."""

    kind: TokenKind
    value: str
    line: int
    col: int
    source_file: str

    def __post_init__(self) -> None:
        if type(self.kind) is not TokenKind:
            raise TypeError("canonical lexical token requires a registered TokenKind")
        if type(self.value) is not str or type(self.source_file) is not str:
            raise TypeError("canonical lexical token text and path must be strings")
        if type(self.line) is not int or type(self.col) is not int:
            raise TypeError("canonical lexical token location must use integer coordinates")


@dataclass(frozen=True, slots=True)
class ReadToken:
    """One lexer token plus the capability and source text that produced it."""

    token: Token | CanonicalLexicalToken
    lexeme: str
    source_slices: tuple[SourceTokenSlice, ...] = ()
    source_id: SourceID | None = None
    kind: TokenKind = field(init=False, repr=False, compare=False)
    value: str = field(init=False, repr=False, compare=False)
    line: int = field(init=False, repr=False, compare=False)
    col: int = field(init=False, repr=False, compare=False)
    source_file: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.lexeme) is not str:
            raise TypeError("ReadToken lexeme must be a string")
        if type(self.source_slices) is not tuple or any(
                type(part) is not SourceTokenSlice for part in self.source_slices):
            raise TypeError("ReadToken source mapping must be an immutable slice tuple")
        tok = self.token
        if self.source_id is None:
            if type(tok) is not Token:
                raise TypeError("AST-only ReadToken requires the original lexer Token")
            if self.source_slices:
                raise ValueError("AST-only token cannot carry canonical source slices")
        else:
            if type(tok) is not CanonicalLexicalToken:
                raise TypeError("canonical ReadToken requires a frozen lexical token")
            if type(self.source_id) is not SourceID:
                raise TypeError("canonical ReadToken requires a SourceID")
            is_synthetic_eof = (
                type(tok) is CanonicalLexicalToken
                and tok.kind is TokenKind.EOF
                and self.lexeme == ""
                and not self.source_slices)
            is_guarded_field_marker = (
                type(tok) is CanonicalLexicalToken
                and tok.kind is TokenKind.GUARDED_FIELD_VALUE
                and self.lexeme == tok.value
                and not self.source_slices)
            if not self.source_slices and not is_synthetic_eof and not is_guarded_field_marker:
                raise ValueError("canonical token requires exact source slices")
            if self.source_slices:
                if len(self.source_slices) == 1:
                    if self.source_slices[0].spelling != self.lexeme:
                        raise ValueError("canonical source slices do not spell the lexer lexeme")
                elif "".join(part.spelling for part in self.source_slices) != self.lexeme:
                    raise ValueError("canonical source slices do not spell the lexer lexeme")
        _RT_SET_KIND(self, tok.kind)
        _RT_SET_VALUE(self, tok.value)
        _RT_SET_LINE(self, tok.line)
        _RT_SET_COL(self, tok.col)
        _RT_SET_SRCFILE(self, tok.source_file)

    @property
    def is_canonical(self) -> bool:
        return self.source_id is not None

    @staticmethod
    def _fast_ast(token: Token, lexeme: str) -> "ReadToken":
        obj = object.__new__(ReadToken)
        _RT_SET_TOKEN(obj, token)
        _RT_SET_LEXEME(obj, lexeme)
        _RT_SET_SLICES(obj, ())
        _RT_SET_SOURCE_ID(obj, None)
        _RT_SET_KIND(obj, token.kind)
        _RT_SET_VALUE(obj, token.value)
        _RT_SET_LINE(obj, token.line)
        _RT_SET_COL(obj, token.col)
        _RT_SET_SRCFILE(obj, token.source_file)
        return obj


_RT_SET_TOKEN = getattr(ReadToken, "token").__set__
_RT_SET_LEXEME = getattr(ReadToken, "lexeme").__set__
_RT_SET_SLICES = getattr(ReadToken, "source_slices").__set__
_RT_SET_SOURCE_ID = getattr(ReadToken, "source_id").__set__
_RT_SET_KIND = getattr(ReadToken, "kind").__set__
_RT_SET_VALUE = getattr(ReadToken, "value").__set__
_RT_SET_LINE = getattr(ReadToken, "line").__set__
_RT_SET_COL = getattr(ReadToken, "col").__set__
_RT_SET_SRCFILE = getattr(ReadToken, "source_file").__set__


@dataclass(frozen=True, slots=True)
class SourceArmPathEntry:
    arm_id: SourceAlternativeID
    guard: GuardID
    # The exact source choice, kept only when every sibling arm was proven
    # unsatisfiable so the single live arm can still be closed as a choice.
    sole_live_choice: SourceChoice | None = field(default=None, compare=False)
    # Position in the parent fragment, independent of logical arm identity.
    choice_index: int | None = field(default=None, compare=False, repr=False)
    # The exact SourceChoice that introduced this path entry when branched on.
    source_choice: SourceChoice | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if type(self.arm_id) not in SourceAlternativeID.__args__:
            raise TypeError("source path requires a registered alternative identity")
        if type(self.guard) is not GuardID:
            raise TypeError("source path requires a GuardID")
        if self.source_choice is not None and type(self.source_choice) is not SourceChoice:
            raise TypeError("source path requires a SourceChoice")


@dataclass(frozen=True, slots=True)
class CanonicalTokenAlternative:
    arm_id: SourceAlternativeID
    guard: GuardID
    input: "CanonicalSourceInput"

    def __post_init__(self) -> None:
        if type(self.arm_id) not in SourceAlternativeID.__args__:
            raise TypeError("canonical alternative requires a registered arm identity")
        if type(self.guard) is not GuardID:
            raise TypeError("canonical alternative requires a GuardID")
        if type(self.input) is not CanonicalSourceInput:
            raise TypeError("canonical alternative requires a canonical input fragment")


@dataclass(frozen=True, slots=True)
class CanonicalTokenChoice:
    """A source choice event; the cursor exposes it without selecting an arm."""

    source_choice: SourceChoice
    alternatives: tuple[CanonicalTokenAlternative, ...]
    source_index: int | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if type(self.source_choice) is not SourceChoice:
            raise TypeError("canonical choice must reference an original SourceChoice")
        if type(self.alternatives) is not tuple or any(
                type(arm) is not CanonicalTokenAlternative for arm in self.alternatives):
            raise TypeError("canonical choice alternatives must be immutable records")
        expected = tuple((arm.arm_id, arm.guard) for arm in self.source_choice.alternatives)
        actual = tuple((arm.arm_id, arm.guard) for arm in self.alternatives)
        if actual != expected:
            raise ValueError("canonical token choice differs from its source arms")


CanonicalCursorItem: TypeAlias = ReadToken | CanonicalTokenChoice


@dataclass(frozen=True, slots=True)
class AstOnlyTokenInput:
    """A token sequence with diagnostic locations but no source provenance."""

    tokens: Sequence[Token]
    source_path: str
    _read_tokens: list[ReadToken | None] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.tokens) not in (list, tuple) or any(
                type(token) is not Token for token in self.tokens):
            raise TypeError("AST-only input requires a lexer-token list or tuple")
        if type(self.source_path) is not str:
            raise TypeError("AST-only diagnostic path must be a string")
        object.__setattr__(self, "_read_tokens", [None] * len(self.tokens))

    def read_token_at(self, position: int) -> ReadToken | None:
        tokens = self.tokens
        if position >= len(tokens):
            return None
        token = tokens[position]
        rt = self._read_tokens
        if position < len(rt):
            cached = rt[position]
            if cached is not None and cached.token is token:
                return cached
        else:
            rt.extend([None] * (len(tokens) - len(rt)))
        cached = ReadToken._fast_ast(token, _ast_lexeme(token))
        rt[position] = cached
        return cached


@dataclass(frozen=True, slots=True)
class CanonicalSourceInput:
    """A cursor fragment tied to an existing, validated SourceTokenDAG."""

    owner: SourceTokenDAG
    source_items: tuple[SourceItem, ...]
    items: tuple[CanonicalCursorItem, ...]
    inherited_arm_path: tuple[SourceArmPathEntry, ...] = ()

    def __post_init__(self) -> None:
        if type(self.owner) is not SourceTokenDAG:
            raise TypeError("canonical input requires its original SourceTokenDAG owner")
        if type(self.source_items) is not tuple or type(self.items) is not tuple:
            raise TypeError("canonical input fragments must be immutable tuples")
        if type(self.inherited_arm_path) is not tuple or any(
                type(entry) is not SourceArmPathEntry for entry in self.inherited_arm_path):
            raise TypeError("canonical input arm path must be immutable registered entries")
        if (self.owner.items is not self.source_items or self.inherited_arm_path) and (
                not _has_source_fragment_at_path(
                    self.owner.items, self.source_items, self.inherited_arm_path)):
            raise ValueError("canonical input fragment is outside its inherited source path")
        source_tokens = (
            frozenset(self.source_items)
            if all(type(it) is SourceToken for it in self.source_items)
            else frozenset(_source_tokens(self.source_items))
        )
        for item in self.items:
            if type(item) is ReadToken:
                if item.source_id != self.owner.source_id:
                    raise ValueError("canonical token belongs to a different SourceID")
                if type(item.token) is not CanonicalLexicalToken:
                    raise TypeError("canonical input cannot retain mutable lexer tokens")
                if any(part.token not in source_tokens for part in item.source_slices):
                    raise ValueError("canonical token slice is not owned by this source DAG")
            elif type(item) is CanonicalTokenChoice:
                if not _contains_choice(self.source_items, item):
                    raise ValueError("canonical choice is not present in this source fragment")
                for source_arm, alternative in zip(
                        item.source_choice.alternatives, item.alternatives, strict=True):
                    if alternative.input.owner is not self.owner:
                        raise ValueError("canonical choice arm changed its DAG owner")
                    if not _same_source_items(source_arm.items, alternative.input.source_items):
                        raise ValueError("canonical choice arm changed its source fragment")
                    expected_path = self.inherited_arm_path + (
                        SourceArmPathEntry(alternative.arm_id, alternative.guard),)
                    if alternative.input.inherited_arm_path != expected_path:
                        raise ValueError("canonical choice arm has an invalid inherited path")
            else:
                raise TypeError("canonical input contains an unregistered cursor item")

    @property
    def source_id(self) -> SourceID:
        return self.owner.source_id


CursorInput: TypeAlias = AstOnlyTokenInput | CanonicalSourceInput
CursorItem: TypeAlias = ReadToken | CanonicalTokenChoice | None


@dataclass(frozen=True, slots=True)
class ProductionCursor:
    """Persistent cursor shared by ordinary and guarded production drivers."""

    input: CursorInput
    position: int = 0

    def __post_init__(self) -> None:
        if type(self.input) not in (AstOnlyTokenInput, CanonicalSourceInput):
            raise TypeError("production cursor requires a registered input capability")
        if type(self.position) is not int or self.position < 0:
            raise ValueError("cursor position must be a non-negative integer")

    def peek(self) -> CursorItem:
        inp = self.input
        pos = self.position
        if type(inp) is CanonicalSourceInput:
            items = inp.items
            return items[pos] if pos < len(items) else None
        ast_inp = cast(AstOnlyTokenInput, inp)
        tokens = ast_inp.tokens
        if pos >= len(tokens):
            return None
        rt = ast_inp._read_tokens
        if pos < len(rt):
            cached = rt[pos]
            if cached is not None and cached.token is tokens[pos]:
                return cached
        return ast_inp.read_token_at(pos)

    @staticmethod
    def _fast(inp: CursorInput, pos: int) -> "ProductionCursor":
        obj = object.__new__(ProductionCursor)
        _PC_SET_INPUT(obj, inp)
        _PC_SET_POS(obj, pos)
        return obj

    def advance(self) -> tuple[CursorItem, "ProductionCursor"]:
        item = self.peek()
        if item is None:
            return None, self
        return item, ProductionCursor._fast(self.input, self.position + 1)

    def fork(self, position: int | None = None) -> "ProductionCursor":
        return ProductionCursor(self.input, self.position if position is None else position)


_PC_SET_INPUT = getattr(ProductionCursor, "input").__set__
_PC_SET_POS = getattr(ProductionCursor, "position").__set__


@dataclass(frozen=True, slots=True)
class CursorReturn:
    """One persistent return edge from a selected source alternative."""

    cursor: ProductionCursor
    parent: "CursorReturn | None" = None

    def __post_init__(self) -> None:
        if type(self.cursor) is not ProductionCursor:
            raise TypeError("cursor return requires a production cursor")
        if self.parent is not None:
            if type(self.parent) is not CursorReturn:
                raise TypeError("cursor return parent must be a persistent return edge")
            if not _same_cursor_source(self.cursor.input, self.parent.cursor.input):
                raise ValueError("cursor return chain crosses source scopes")


@dataclass(frozen=True, slots=True)
class BranchCursor:
    """A branch-local cursor with persistent return points to common suffixes."""

    current: ProductionCursor
    returns: CursorReturn | None = None

    def __post_init__(self) -> None:
        if type(self.current) is not ProductionCursor:
            raise TypeError("branch cursor requires a production cursor")
        if self.returns is not None:
            if type(self.returns) is not CursorReturn:
                raise TypeError("branch cursor requires a persistent return edge")
            if not _same_cursor_source(self.current.input, self.returns.cursor.input):
                raise ValueError("branch return points must remain source-local")

    def _normalized(self) -> "BranchCursor":
        if self.returns is None:
            return self
        current = self.current
        returns: CursorReturn | None = self.returns
        while current.peek() is None and returns:
            current = returns.cursor
            returns = returns.parent
        if current is self.current and returns is self.returns:
            return self
        return BranchCursor(current, returns)

    def peek(self) -> CursorItem:
        if self.returns is None:
            cur = self.current
            inp = cur.input
            pos = cur.position
            if type(inp) is CanonicalSourceInput:
                items = inp.items
                return items[pos] if pos < len(items) else None
            ast_inp = cast(AstOnlyTokenInput, inp)
            tokens = ast_inp.tokens
            if pos >= len(tokens):
                return None
            rt = ast_inp._read_tokens
            if pos < len(rt):
                cached = rt[pos]
                if cached is not None and cached.token is tokens[pos]:
                    return cached
            return ast_inp.read_token_at(pos)
        return self._normalized().current.peek()

    @staticmethod
    def _fast(current: ProductionCursor, returns: CursorReturn | None) -> "BranchCursor":
        obj = object.__new__(BranchCursor)
        _BC_SET_CUR(obj, current)
        _BC_SET_RET(obj, returns)
        return obj

    def advance(self) -> tuple[CursorItem, "BranchCursor"]:
        if self.returns is None:
            cur = self.current
            inp = cur.input
            pos = cur.position
            if type(inp) is CanonicalSourceInput:
                items = inp.items
                item: CursorItem = items[pos] if pos < len(items) else None
            else:
                ast_inp = cast(AstOnlyTokenInput, inp)
                tokens = ast_inp.tokens
                if pos >= len(tokens):
                    item = None
                else:
                    rt = ast_inp._read_tokens
                    cached = rt[pos] if pos < len(rt) else None
                    if cached is not None and cached.token is tokens[pos]:
                        item = cached
                    else:
                        item = ast_inp.read_token_at(pos)
            if item is None:
                return None, self
            if type(item) is CanonicalTokenChoice:
                raise ValueError("canonical choice must be selected before advancing")
            return item, BranchCursor._fast(
                ProductionCursor._fast(inp, pos + 1), None)
        normalized = self._normalized()
        item = normalized.current.peek()
        if item is None:
            return None, normalized
        if isinstance(item, CanonicalTokenChoice):
            raise ValueError("canonical choice must be selected before advancing")
        advanced = ProductionCursor._fast(
            normalized.current.input, normalized.current.position + 1)
        return item, BranchCursor._fast(advanced, normalized.returns)

    def at_position(self, pos: int) -> "BranchCursor":
        if self.returns is None:
            return BranchCursor._fast(
                ProductionCursor._fast(self.current.input, pos), None)
        return BranchCursor._fast(
            ProductionCursor._fast(self.current.input, pos), self.returns)

    def select(self, alternative: CanonicalTokenAlternative) -> "BranchCursor":
        normalized = self._normalized()
        item = normalized.current.peek()
        if not isinstance(item, CanonicalTokenChoice):
            raise ValueError("branch selection requires a canonical token choice")
        if type(alternative) is not CanonicalTokenAlternative or alternative not in item.alternatives:
            raise ValueError("selected alternative is not an arm of the current source choice")
        parent_suffix = ProductionCursor(
            normalized.current.input, normalized.current.position + 1)
        return BranchCursor(
            ProductionCursor(alternative.input),
            CursorReturn(parent_suffix, normalized.returns),
        )

    def skip_choice(self) -> "BranchCursor":
        """Skip a partial choice along its implicit fall-through edge."""
        normalized = self._normalized()
        item = normalized.current.peek()
        if not isinstance(item, CanonicalTokenChoice):
            raise ValueError("branch skip requires a canonical token choice")
        parent_suffix = ProductionCursor(
            normalized.current.input, normalized.current.position + 1)
        return BranchCursor(parent_suffix, normalized.returns)


_BC_SET_CUR = getattr(BranchCursor, "current").__set__
_BC_SET_RET = getattr(BranchCursor, "returns").__set__

def _ast_lexeme(token: Token) -> str:
    """Return the lexer's spelling without inventing canonical source text."""
    if token.kind.name in {"EOL", "EOF"}:
        return ""
    return token.value


def _same_cursor_source(left: CursorInput, right: CursorInput) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, AstOnlyTokenInput) and isinstance(right, AstOnlyTokenInput):
        return left.source_path == right.source_path
    if isinstance(left, CanonicalSourceInput) and isinstance(right, CanonicalSourceInput):
        return left.owner is right.owner
    return False


def _source_tokens(items: tuple[SourceItem, ...]) -> tuple[SourceToken, ...]:
    found: list[SourceToken] = []
    pending = list(reversed(items))
    while pending:
        item = pending.pop()
        if type(item) is SourceToken:
            found.append(item)
        elif type(item) is SourceChoice:
            for alternative in reversed(item.alternatives):
                pending.extend(reversed(alternative.items))
    return tuple(found)


def _contains_choice(items: tuple[SourceItem, ...], choice: CanonicalTokenChoice) -> bool:
    expected = choice.source_choice
    index = choice.source_index
    if index is not None:
        return 0 <= index < len(items) and items[index] is expected
    pending = list(reversed(items))
    while pending:
        item = pending.pop()
        if type(item) is SourceChoice:
            if item is expected:
                return True
            for alternative in reversed(item.alternatives):
                pending.extend(reversed(alternative.items))
    return False


def _same_source_items(
    left: tuple[SourceItem, ...], right: tuple[SourceItem, ...],
) -> bool:
    return len(left) == len(right) and all(
        first is second for first, second in zip(left, right, strict=True))


def _has_source_fragment_at_path(
    root: tuple[SourceItem, ...],
    fragment: tuple[SourceItem, ...],
    target_path: tuple[SourceArmPathEntry, ...],
) -> bool:
    """Return True if *fragment* appears as a contiguous DAG slice at *target_path*."""
    if not target_path:
        return _is_identity_subsequence(root, fragment)
    target_len = len(target_path)
    pending: list[tuple[tuple[SourceItem, ...], int]] = [(root, 0)]
    while pending:
        items, depth = pending.pop()
        if depth == target_len:
            if _is_identity_subsequence(items, fragment):
                return True
            continue
        expected = target_path[depth]
        exp_arm = expected.arm_id
        exp_guard = expected.guard
        # Adapter paths carry the exact occurrence. Independently constructed
        # paths can omit positions and require searching matching siblings.
        index = expected.choice_index
        if index is not None and not 0 <= index < len(items):
            continue
        for item in reversed(items) if index is None else (items[index],):
            if type(item) is SourceChoice:
                for alternative in reversed(item.alternatives):
                    if alternative.arm_id == exp_arm and alternative.guard == exp_guard:
                        pending.append((alternative.items, depth + 1))
    return False


def _is_identity_subsequence(
    items: tuple[SourceItem, ...], fragment: tuple[SourceItem, ...],
) -> bool:
    if items is fragment:
        return True
    frag_len = len(fragment)
    if frag_len == 0:
        return not items
    items_len = len(items)
    if frag_len > items_len:
        return False
    first = fragment[0]
    last_start = items_len - frag_len
    for start in range(last_start + 1):
        if items[start] is not first:
            continue
        matched = True
        for offset in range(1, frag_len):
            if items[start + offset] is not fragment[offset]:
                matched = False
                break
        if matched:
            return True
    return False
