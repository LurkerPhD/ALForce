"""Adapt a normalized source token DAG to the canonical production cursor."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Iterable, cast

from alforce.hir.source_macro_provenance import validate_token_dag_sequence
from alforce.hir.source_model import (
    SourceForm,
    SourceItem,
    SourceNormalizationConfig,
    SourceToken,
    SourceTokenDAG,
    SourceTokenSlice,
    SourceChoice,
)
from alforce.lexer.lexer import FortranLexer, Token, TokenKind
from alforce.parser.production_cursor import (
    CanonicalLexicalToken,
    CanonicalSourceInput,
    CanonicalTokenAlternative,
    CanonicalTokenChoice,
    ReadToken,
    SourceArmPathEntry,
    _source_fragment_paths,
)


@dataclass(frozen=True, slots=True)
class _MappedRun:
    text: str
    tokens: tuple[SourceToken, ...]
    token_starts: tuple[int, ...]
    token_ends: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _BoundaryEdge:
    token: SourceToken | None
    empty: bool


def build_canonical_source_input(
    dag: SourceTokenDAG,
    source_path: str,
    normalization: SourceNormalizationConfig,
) -> CanonicalSourceInput:
    """Lex an attested DAG and retain exact token-occurrence slices.

    The caller supplies the normalization record explicitly so source form and
    preprocessing mode cannot be guessed from a path or reconstructed from
    active macro state. Source choices remain choice records in cursor input.
    """
    if type(dag) is not SourceTokenDAG:
        raise TypeError("canonical source adapter requires a SourceTokenDAG")
    if type(source_path) is not str or not source_path:
        raise ValueError("canonical source adapter requires a diagnostic source path")
    if type(normalization) is not SourceNormalizationConfig:
        raise TypeError("canonical source adapter requires explicit normalization info")
    if dag.normalization != normalization:
        raise ValueError("explicit source normalization differs from the DAG authority")
    validate_token_dag_sequence(dag)
    return _adapt_fragment(dag, dag.items, (), source_path, normalization,
                           include_eof=True)


def _adapt_fragment(
    dag: SourceTokenDAG,
    source_items: tuple[SourceItem, ...],
    arm_path: tuple[SourceArmPathEntry, ...],
    source_path: str,
    normalization: SourceNormalizationConfig,
    *, include_eof: bool,
) -> CanonicalSourceInput:
    source_paths = _source_fragment_paths(dag.items, source_items)
    if arm_path in source_paths:
        source_arm_path = arm_path
    else:
        inherited_candidates = tuple(
            path for path in source_paths
            if len(path) <= len(arm_path)
            and arm_path[:len(path)] == path
        )
        if inherited_candidates:
            source_arm_path = max(inherited_candidates, key=len)
        elif len(source_paths) == 1:
            source_arm_path = source_paths[0]
        else:
            raise ValueError(
                "source fragment does not have one exact inherited arm path")
    canonical_items: list[ReadToken | CanonicalTokenChoice] = []
    run: list[SourceToken] = []
    logical_fragment = bool(source_arm_path)
    after_choice = False

    def flush() -> None:
        nonlocal after_choice
        if run:
            canonical_items.extend(_lex_run(
                tuple(run), dag, source_path, normalization,
                logical_fragment=logical_fragment,
                after_choice=after_choice))
            run.clear()
            after_choice = False

    for item in source_items:
        if isinstance(item, SourceToken):
            run.append(item)
            continue
        if hasattr(item, "marker") and hasattr(item, "choice"):
            flush()
            span = item.choice.origin.source_span
            canonical_items.append(ReadToken(
                CanonicalLexicalToken(
                    TokenKind.GUARDED_FIELD_VALUE, item.marker,
                    span.start_line, span.start_column,
                    str(item.choice.origin.file_id.key[0])),
                item.marker, (), dag.source_id))
            logical_fragment = True
            continue
        if not isinstance(item, SourceChoice):
            raise TypeError(f"unregistered source DAG item {type(item).__name__}")
        flush()
        _reject_choice_boundary_joins(source_items, item, normalization)
        alternatives: list[CanonicalTokenAlternative] = []
        for source_arm in item.alternatives:
            arm_path_next = source_arm_path + (SourceArmPathEntry(
                source_arm.arm_id, source_arm.guard),)
            arm_input = _adapt_fragment(
                dag, source_arm.items, arm_path_next, source_path, normalization,
                include_eof=False)
            alternatives.append(CanonicalTokenAlternative(
                source_arm.arm_id, source_arm.guard, arm_input))
        canonical_items.append(CanonicalTokenChoice(item, tuple(alternatives)))
        logical_fragment = True
        after_choice = True
    flush()
    if include_eof:
        canonical_items.append(_eof_token(dag, source_path))
    return CanonicalSourceInput(
        dag, source_items, tuple(canonical_items), source_arm_path)


def _eof_token(dag: SourceTokenDAG, source_path: str) -> ReadToken:
    return ReadToken(
        CanonicalLexicalToken(TokenKind.EOF, "", 1, 1, source_path),
        "", (), dag.source_id)


def _mapped_run(tokens: tuple[SourceToken, ...]) -> _MappedRun:
    chunks: list[str] = []
    tok_list: list[SourceToken] = []
    starts: list[int] = []
    ends: list[int] = []
    pos = 0
    for token in tokens:
        if type(token) is not SourceToken:
            raise TypeError("lexer run contains an unregistered source token")
        sp = token.spelling
        n = len(sp)
        chunks.append(sp)
        if n:
            tok_list.append(token)
            starts.append(pos)
            pos += n
            ends.append(pos)
    return _MappedRun("".join(chunks), tuple(tok_list), tuple(starts), tuple(ends))


def _lex_run(
    source_tokens: tuple[SourceToken, ...],
    dag: SourceTokenDAG,
    source_path: str,
    normalization: SourceNormalizationConfig,
    *, logical_fragment: bool = False,
    after_choice: bool = False,
) -> tuple[ReadToken, ...]:
    mapped = _mapped_run(source_tokens)
    padding = ""
    if normalization.form is SourceForm.FIXED and logical_fragment:
        first = next((index for index, char in enumerate(mapped.text)
                      if char not in " \t"), None)
        if (first is not None and first < 6 and mapped.text[first] not in "\r\n"):
            tok_i = bisect_right(mapped.token_ends, first)
            if (tok_i < len(mapped.tokens)
                    and mapped.tokens[tok_i].origin.source_span.start_column > 6):
                # A DAG choice may split an already-normalized fixed-form logical
                # line. Supply only the missing card prefix to the existing lexer;
                # it is excluded from every returned source slice.
                padding = "      "
    pad_len = len(padding)
    lexer_text = padding + mapped.text
    is_fixed = normalization.form is SourceForm.FIXED
    lexer = FortranLexer(
        lexer_text, source_path,
        free_format=not is_fixed)
    lexical_tokens = lexer.tokenize()
    line_starts = _line_starts(lexer_text)
    fixed_indents: dict[int, int] = {}
    result: list[ReadToken] = []
    previous_end = -1
    tok_idx = 0
    last_fid: object = None
    last_source_file = ""
    for token in lexical_tokens:
        if token.kind is TokenKind.EOF:
            continue
        span_or_offsets = _token_span_or_offsets(
            token, lexer_text, line_starts,
            fixed_form=is_fixed, fixed_indents=fixed_indents)
        if span_or_offsets is None:
            # The lexer emits an EOL for a final unterminated line as a parser
            # convenience. No source-backed token is created for that marker.
            if token.kind is TokenKind.EOL:
                continue
            raise ValueError("lexer token has no exact source span in its normalized DAG run")
        if len(span_or_offsets) == 2 and type(span_or_offsets[0]) is bool:
            start, end = cast(tuple[bool, tuple[int, int]], span_or_offsets)[1]
            if start < previous_end:
                raise ValueError("lexer token spans overlap or have ambiguous source order")
            previous_end = end
            if start < pad_len:
                raise ValueError("lexer token overlaps the synthetic fixed-form prefix")
            slices, tok_idx = _source_slices_range(
                mapped, start - pad_len, end - pad_len, tok_idx)
        else:
            offsets = cast(tuple[int, ...], span_or_offsets)
            if not offsets:
                if token.kind is TokenKind.EOL:
                    continue
                raise ValueError("lexer token has no exact source span in its normalized DAG run")
            start, end = offsets[0], offsets[-1] + 1
            if start < previous_end:
                raise ValueError("lexer token spans overlap or have ambiguous source order")
            previous_end = end
            if any(offset < pad_len for offset in offsets):
                raise ValueError("lexer token overlaps the synthetic fixed-form prefix")
            slices = _source_slices(mapped, (offset - pad_len for offset in offsets))
        if not slices:
            raise ValueError("lexer token has no mapped original source slices")
        lexeme = slices[0].spelling if len(slices) == 1 else "".join(part.spelling for part in slices)
        first_source = slices[0].token
        span = first_source.origin.source_span
        fid = first_source.origin.file_id
        if fid is last_fid:
            source_file = last_source_file
        else:
            source_file_key = fid.key[0]
            if not isinstance(source_file_key, str):
                raise TypeError("source token FileID does not provide a textual source path")
            source_file = source_file_key
            last_fid = fid
            last_source_file = source_file
        if type(token.value) is not str:
            raise TypeError("existing lexer produced a non-string canonical token value")
        frozen = CanonicalLexicalToken(
            token.kind, token.value, span.start_line, span.start_column,
            source_file)
        result.append(ReadToken(frozen, lexeme, slices, dag.source_id))
    if after_choice and "\n" in mapped.text:
        nl_pos = mapped.text.find("\n")
        prefix = mapped.text[:nl_pos]
        stripped_prefix = prefix.lstrip(" \t\r")
        if (stripped_prefix == "" or (not is_fixed and stripped_prefix.startswith("!"))) and (
            not result or result[0].token.kind is not TokenKind.EOL
        ):
            eol_slices, _ = _source_slices_range(mapped, nl_pos, nl_pos + 1, 0)
            if eol_slices:
                first_eol = eol_slices[0].token
                eol_span = first_eol.origin.source_span
                eol_fid = first_eol.origin.file_id.key[0]
                if isinstance(eol_fid, str):
                    eol_lexeme = "".join(part.spelling for part in eol_slices)
                    eol_tok = CanonicalLexicalToken(
                        TokenKind.EOL, "\n", eol_span.start_line, eol_span.start_column, eol_fid
                    )
                    result.insert(0, ReadToken(eol_tok, eol_lexeme, eol_slices, dag.source_id))
    return tuple(result)


def _line_starts(text: str) -> tuple[int, ...]:
    starts = [0]
    pos = text.find("\n")
    while pos >= 0:
        pos += 1
        starts.append(pos)
        pos = text.find("\n", pos)
    return tuple(starts)


def _line_column_offset(
    line: int, column: int, text: str, line_starts: tuple[int, ...],
) -> int:
    if line < 1 or line > len(line_starts) or column < 1:
        raise ValueError("lexer reported a source position outside its input run")
    offset = line_starts[line - 1] + column - 1
    if offset > len(text):
        raise ValueError("lexer token starts beyond its normalized input run")
    return offset


def _token_span_or_offsets(
    token: Token,
    text: str,
    line_starts: tuple[int, ...],
    *,
    fixed_form: bool = False,
    fixed_indents: dict[int, int] | None = None,
) -> tuple[bool, tuple[int, int]] | tuple[int, ...] | None:
    """Return `(True, (start, end))` for contiguous tokens, else `_token_character_offsets`."""
    kind = token.kind
    if kind is TokenKind.EOL:
        line_start = _line_column_offset(token.line, 1, text, line_starts)
        newline = text.find("\n", line_start)
        return (True, (newline, newline + 1)) if newline >= 0 else None
    column = token.col
    if (fixed_form and kind not in (
            TokenKind.LABEL, TokenKind.OMP_DIRECTIVE, TokenKind.CPP_DIRECTIVE)):
        if fixed_indents is not None and token.line in fixed_indents:
            indent = fixed_indents[token.line]
        else:
            line_start = _line_column_offset(token.line, 1, text, line_starts)
            line_end = text.find("\n", line_start)
            if line_end < 0:
                line_end = len(text)
            source_field_start = min(line_start + 6, line_end)
            source_field = text[source_field_start:line_end]
            indent = len(source_field) - len(source_field.lstrip())
            if fixed_indents is not None:
                fixed_indents[token.line] = indent
        column += indent
    start = _line_column_offset(token.line, column, text, line_starts)
    if kind is TokenKind.OMP_DIRECTIVE:
        line_end = text.find("\n", start)
        if line_end < 0:
            line_end = len(text)
        return (True, (start, line_end))
    if kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
        val = token.value
        end = start + len(val)
        if end <= len(text):
            seg = text[start:end]
            if seg == val or seg.casefold() == val.casefold():
                return (True, (start, end))
        return _token_character_offsets(token, text, line_starts, fixed_form=fixed_form)
    if fixed_form and kind is TokenKind.HOLLERITH:
        return _token_character_offsets(token, text, line_starts, fixed_form=fixed_form)
    width = len(token.value)
    if width == 0:
        return ()
    end = start + width
    if end > len(text):
        raise ValueError("lexer token extends beyond its normalized source run")
    raw = text[start:end]
    if kind is TokenKind.HEX_LIT and (
            len(raw) == width and token.value[:2].casefold() == "z'"
            and token.value.endswith("'")
            and raw[:1] == "'" and raw[-2:].casefold() == "'z"
            and raw[1:-2] == token.value[2:-1]):
        return (True, (start, end))
    if fixed_form and kind is not TokenKind.STRING_LIT:
        if raw == token.value or raw.casefold() == token.value.casefold():
            return (True, (start, end))
        return _token_character_offsets(token, text, line_starts, fixed_form=fixed_form)
    if kind in (TokenKind.OCTAL_LIT, TokenKind.BINARY_LIT) and len(token.value) == len(raw):
        radix_marker = token.value[0]
        if ((radix_marker in "Oo" and raw[-1:].casefold() == "o"
             and token.value[1:].casefold() == raw[:-1].casefold())
                or (radix_marker in "Bb" and raw[-1:].casefold() == "b"
                    and token.value[1:].casefold() == raw[:-1].casefold())):
            return (True, (start, end))
    if raw == token.value or raw.casefold() == token.value.casefold():
        return (True, (start, end))
    return _token_character_offsets(token, text, line_starts, fixed_form=fixed_form)


def _token_character_offsets(
    token: Token, text: str, line_starts: tuple[int, ...], *, fixed_form: bool = False,
) -> tuple[int, ...]:
    if token.kind is TokenKind.EOL:
        line_start = _line_column_offset(token.line, 1, text, line_starts)
        newline = text.find("\n", line_start)
        return (newline,) if newline >= 0 else ()
    column = token.col
    if (fixed_form and token.kind not in (
            TokenKind.LABEL, TokenKind.OMP_DIRECTIVE, TokenKind.CPP_DIRECTIVE)):
        line_start = _line_column_offset(token.line, 1, text, line_starts)
        line_end = text.find("\n", line_start)
        if line_end < 0:
            line_end = len(text)
        source_field_start = min(line_start + 6, line_end)
        source_field = text[source_field_start:line_end]
        column += len(source_field) - len(source_field.lstrip())
    start = _line_column_offset(token.line, column, text, line_starts)
    if token.kind is TokenKind.OMP_DIRECTIVE:
        line_end = text.find("\n", start)
        if line_end < 0:
            line_end = len(text)
        return tuple(range(start, line_end))
    if token.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT,
                      TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
        numeric_offsets: list[int] = []
        cursor = start
        for expected in token.value:
            while cursor < len(text) and text[cursor].isspace():
                cursor += 1
            if cursor >= len(text) or text[cursor].casefold() != expected.casefold():
                raise ValueError("numeric lexer value has an ambiguous normalized source span")
            numeric_offsets.append(cursor)
            cursor += 1
        return tuple(numeric_offsets)
    if fixed_form and token.kind is TokenKind.HOLLERITH:
        marker = token.value.upper().find("H")
        if marker <= 0:
            raise ValueError("Hollerith lexer value has no count marker")
        hollerith_offsets: list[int] = []
        cursor = start
        for expected in token.value[:marker]:
            while cursor < len(text) and text[cursor] in " \t":
                cursor += 1
            if cursor >= len(text) or text[cursor].casefold() != expected.casefold():
                raise ValueError("Hollerith count cannot be mapped to its source spelling")
            hollerith_offsets.append(cursor)
            cursor += 1
        while cursor < len(text) and text[cursor] in " \t":
            cursor += 1
        if cursor >= len(text) or text[cursor].casefold() != "h":
            raise ValueError("Hollerith marker cannot be mapped to its source spelling")
        hollerith_offsets.append(cursor)
        cursor += 1
        payload = token.value[marker + 1:]
        end = cursor + len(payload)
        if end > len(text) or text[cursor:end] != payload:
            raise ValueError("Hollerith payload cannot be mapped to its exact source spelling")
        hollerith_offsets.extend(range(cursor, end))
        return tuple(hollerith_offsets)
    width = len(token.value)
    if width == 0:
        return ()
    end = start + width
    if end > len(text):
        raise ValueError("lexer token extends beyond its normalized source run")
    raw = text[start:end]
    if token.kind is TokenKind.HEX_LIT:
        # Some compilers accept the nonstandard postfix-radix BOZ extension.
        # The lexer normalizes it to prefix form, while the source slice must
        # retain the exact spelling (for example, 'abc'z).
        if (len(raw) == width and token.value[:2].casefold() == "z'"
                and token.value.endswith("'")
                and raw[:1] == "'" and raw[-2:].casefold() == "'z"
                and raw[1:-2] == token.value[2:-1]):
            return tuple(range(start, end))
    if fixed_form and token.kind is not TokenKind.STRING_LIT:
        fixed_offsets: list[int] = []
        cursor = start
        for expected in token.value:
            while cursor < len(text) and text[cursor] in " \t":
                cursor += 1
            if cursor >= len(text) or text[cursor].casefold() != expected.casefold():
                raise ValueError("fixed-form token cannot be mapped across insignificant blanks")
            fixed_offsets.append(cursor)
            cursor += 1
        return tuple(fixed_offsets)
    if token.kind in (TokenKind.OCTAL_LIT, TokenKind.BINARY_LIT) and len(token.value) == len(raw):
        radix_marker = token.value[0]
        matches = (radix_marker in "Oo" and raw[-1:].casefold() == "o"
                   and token.value[1:].casefold() == raw[:-1].casefold()) or (
                   radix_marker in "Bb" and raw[-1:].casefold() == "b"
                   and token.value[1:].casefold() == raw[:-1].casefold())
        if matches:
            return tuple(range(start, end))
    if raw.casefold() != token.value.casefold():
        l_start = _line_column_offset(token.line, 1, text, line_starts)
        l_end = text.find("\n", l_start)
        if l_end < 0:
            l_end = len(text)
        line_str = text[l_start:l_end]
        leading = len(line_str) - len(line_str.lstrip(" \t"))
        adj = start + leading
        if (adj + width <= len(text)
                and text[adj:adj + width].casefold() == token.value.casefold()):
            return tuple(range(adj, adj + width))
        raise ValueError("lexer token value cannot be mapped to one exact source interval")
    return tuple(range(start, end))


def _source_slices_range(
    mapped: _MappedRun,
    start: int,
    end: int,
    tok_idx: int,
) -> tuple[tuple[SourceTokenSlice, ...], int]:
    tokens = mapped.tokens
    token_starts = mapped.token_starts
    token_ends = mapped.token_ends
    n_toks = len(tokens)
    if start < 0 or end > len(mapped.text) or start > end:
        raise ValueError("lexer source offset is not covered by a DAG token")
    if start == end:
        return (), tok_idx
    if tok_idx >= n_toks or token_starts[tok_idx] > start:
        tok_idx = bisect_right(token_ends, start)
    else:
        while tok_idx < n_toks and token_ends[tok_idx] <= start:
            tok_idx += 1
    result: list[SourceTokenSlice] = []
    pos = start
    while pos < end:
        if tok_idx >= n_toks:
            raise ValueError("lexer source offset is not covered by a DAG token")
        t_start = token_starts[tok_idx]
        t_end = token_ends[tok_idx]
        if pos < t_start:
            raise ValueError("lexer source offset is not covered by a DAG token")
        seg_end = end if end < t_end else t_end
        result.append(SourceTokenSlice(tokens[tok_idx], pos - t_start, seg_end - t_start))
        pos = seg_end
        if pos == t_end:
            tok_idx += 1
    return tuple(result), tok_idx


def _source_slices(
    mapped: _MappedRun, offsets: Iterable[int],
) -> tuple[SourceTokenSlice, ...]:
    result: list[SourceTokenSlice] = []
    tokens = mapped.tokens
    token_starts = mapped.token_starts
    token_ends = mapped.token_ends
    text_len = len(mapped.text)
    n_toks = len(tokens)
    cur_tok: SourceToken | None = None
    cur_start = 0
    cur_end = 0
    for offset in offsets:
        if offset < 0 or offset >= text_len:
            raise ValueError("lexer source offset is not covered by a DAG token")
        idx = bisect_right(token_ends, offset)
        if idx >= n_toks:
            raise ValueError("lexer source offset is not covered by a DAG token")
        token = tokens[idx]
        local_offset = offset - token_starts[idx]
        if cur_tok is token and cur_end == local_offset:
            cur_end = local_offset + 1
        else:
            if cur_tok is not None:
                result.append(SourceTokenSlice(cur_tok, cur_start, cur_end))
            cur_tok = token
            cur_start = local_offset
            cur_end = local_offset + 1
    if cur_tok is not None:
        result.append(SourceTokenSlice(cur_tok, cur_start, cur_end))
    return tuple(result)


def _edge_outcomes(
    items: tuple[SourceItem, ...], *, from_start: bool,
) -> tuple[_BoundaryEdge, ...]:
    ordered = items if from_start else tuple(reversed(items))
    outcomes: list[_BoundaryEdge] = []
    has_open_paths = True
    for item in ordered:
        if not has_open_paths:
            break
        if isinstance(item, SourceToken):
            edge_char = item.spelling[:1] if from_start else item.spelling[-1:]
            if edge_char and edge_char.isspace():
                outcomes.append(_BoundaryEdge(None, False))
            elif item.spelling:
                outcomes.append(_BoundaryEdge(item, False))
            else:
                continue
            has_open_paths = False
        elif isinstance(item, SourceChoice):
            branch_outcomes = tuple(
                edge for alternative in item.alternatives
                for edge in _edge_outcomes(alternative.items, from_start=from_start))
            outcomes.extend(branch_outcomes)
            has_open_paths = any(edge.empty for edge in branch_outcomes)
        else:
            raise TypeError(f"unregistered source DAG item {type(item).__name__}")
    if has_open_paths:
        outcomes.append(_BoundaryEdge(None, True))
    return tuple(outcomes)


def _reject_choice_boundary_joins(
    items: tuple[SourceItem, ...], choice: SourceChoice,
    normalization: SourceNormalizationConfig,
) -> None:
    choice_index = next((index for index, item in enumerate(items)
                         if item is choice), None)
    if choice_index is None:
        raise ValueError("source choice is absent from its containing DAG fragment")
    left_edges = _edge_outcomes(items[:choice_index], from_start=False)
    right_edges = _edge_outcomes(items[choice_index + 1:], from_start=True)
    for alternative in choice.alternatives:
        first_edges = _edge_outcomes(alternative.items, from_start=True)
        last_edges = _edge_outcomes(alternative.items, from_start=False)
        pairs = [(left.token, first.token) for left in left_edges
                 for first in first_edges]
        pairs.extend((last.token, right.token) for last in last_edges
                     for right in right_edges)
        if any(edge.empty for edge in (*first_edges, *last_edges)):
            pairs.extend((left.token, right.token) for left in left_edges
                         for right in right_edges)
        for left, right in pairs:
            if left is None or right is None:
                continue
            if _tokens_join(left.spelling, right.spelling, normalization):
                raise ValueError(
                    "source choice boundary cuts across a lexer-recognized token")


def _tokens_join(
    left: str, right: str, normalization: SourceNormalizationConfig,
) -> bool:
    fixed_form = normalization.form is SourceForm.FIXED

    def tokenize(text: str) -> tuple[tuple[TokenKind, str], ...]:
        source = ("      " + text) if fixed_form else text
        return tuple((token.kind, token.value)
                     for token in FortranLexer(
                         source, free_format=not fixed_form).tokenize()
                     if token.kind not in (TokenKind.EOL, TokenKind.EOF))

    separate = tokenize(left) + tokenize(right)
    combined = tokenize(left + right)
    return separate != combined
