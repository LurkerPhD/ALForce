"""Shared fixed/free source normalization primitives with origin mapping."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Tuple, cast

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import GuardID
from alforce.hir.source_model import (
    SourceEvent, SourceFile, SourceTextEvent, SourceToken)
from alforce.lexer.lexer import (
    STATEMENT_OPENING_KEYWORDS, FortranLexer, is_omp_directive, omp_directive)

_FIXED_FORM_COL_WIDTH = 72  # F77 fixed-format code field width (columns 1-72)
# A sentinelled compiler directive (OpenMP `!$omp`, `!dir$`, ...) is a
# statement, not a comment (F2018 6.2 and the compiler-directive rules), so
# its text is program text for the preprocessor too — gfortran's cpp expands
# macros there.  Column-1 `c$`/`*$` spellings are covered by the caller.
_BANG_DIRECTIVE = re.compile(r"^!\s*(?:\$|dir\$|dec\$|gcc\$|ibm\$|pgi\$|omp\b)", re.I)


def _is_sentinel_directive_line(text: str) -> bool:
    """True for a sentinelled directive line (``!$omp``, ``!dir$``, ...)."""
    return _BANG_DIRECTIVE.match(text.lstrip()) is not None


def _is_fixed_comment_line(text: str) -> bool:
    """True for a fixed-form column-1 comment line (``C``/``c``/``*``).

    ``$`` sentinels (``c$omp``) are directives, not comments.
    """
    return text[:1] in ("C", "c", "*") and text[1:2] != "$"


def line_has_comment_syntax(text: str, *, fixed_form: bool) -> bool:
    """Cheap precondition for ``comment_free_spans``: can a comment hide here?

    A sentinelled directive line is program text (cpp expands macros in it),
    and a fixed-form column-1 comment line is entirely comment, so neither
    case reaches the character scan.  Any other line needs scanning only when
    it carries a comment opener or lies in fixed form (where the whole line
    may be a comment).
    """
    if _is_sentinel_directive_line(text):
        return False
    return ("!" in text or "/*" in text
            or (fixed_form and _is_fixed_comment_line(text)))

# A column-1 ``C``/``c``/``*`` line is only EVIDENCE that the file is fixed
# form when it cannot be a free-form statement.  What may open a statement is
# defined by the lexer, so both halves of the test read that authority rather
# than a hand-maintained subset:
#
#   * the statement keyword itself — ``contains``, ``class(...)``, ``case
#     default``, ``close(...)`` all open free-form statements in column 1
#     (``STATEMENT_OPENING_KEYWORDS``);
#   * a name continued by an operator — ``ctol_loc = 1``, ``c(1) = ...``,
#     ``c%x = ...``, ``c => t``, ``c, i = ...`` — the column-1 letter is the
#     first letter of an ordinary identifier, and the identifier may be any
#     length (``ctol_loc`` is as much a name as ``c``);
#   * a named construct — ``check:do``, ``check: do``, ``cloop : do`` — whose
#     leading C is the construct NAME, followed by a construct keyword.
_CONSTRUCT_KEYWORDS = frozenset({
    'DO', 'IF', 'SELECT', 'WHERE', 'FORALL', 'INTERFACE', 'BLOCK',
    'ASSOCIATE', 'TYPE', 'CRITICAL', 'CHANGE'})
_NAMED_CONSTRUCT = re.compile(
    r"\s*[A-Za-z][A-Za-z0-9_]*\s*:\s*([A-Za-z][A-Za-z0-9_]*)")
_LEADING_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
_STATEMENT_OPERATOR = re.compile(r"\s*(?:=>|::|=|\(|%|,|\[)")


def _column1_opens_free_statement(text: str) -> bool:
    """Can *text* (a column-1 ``C``/``c``/``*`` line) be a free-form statement?

    ``False`` means the line reads as fixed-form comment text.
    """
    named = _NAMED_CONSTRUCT.match(text)
    if named is not None and named.group(1).upper() in _CONSTRUCT_KEYWORDS:
        return True
    stem = _LEADING_NAME.match(text)
    if stem is not None and stem.group(0).upper() in STATEMENT_OPENING_KEYWORDS:
        return True
    name = _LEADING_NAME.match(text)
    return (name is not None
            and _STATEMENT_OPERATOR.match(text[name.end():]) is not None)


def _is_fixed_format(filepath: str, source_text: str | None = None) -> bool:
    """Determine source form from its explicit text and path facts."""
    ext = os.path.splitext(filepath)[1].lower()
    # .f90, .f95, .f03, .f08, .F90 etc are free format by default
    if ext in {'.f90', '.f95', '.f03', '.f08',
               '.F90', '.F95', '.F03', '.F08'}:
        # Heuristic: check if the file uses fixed-format comment lines
        # (c or C in column 1). Some .f90 files (e.g., DEC STRUCTURE
        # examples) use fixed-format layout despite the .f90 extension.
        # Such a comment line is recognised as fixed only when its text
        # cannot open a free-form statement; see
        # ``_column1_opens_free_statement`` for the statement-shape test.
        try:
            if source_text is None:
                with open(filepath, 'r', encoding='utf-8', errors='surrogateescape') as f:
                    source_lines = f.readlines()
            else:
                source_lines = source_text.splitlines()
            for line in source_lines:
                stripped = line.rstrip('\n\r')
                if not stripped or stripped[0] not in 'Cc*':
                    continue
                if not _column1_opens_free_statement(stripped):
                    return True
        except OSError as e:
            # Unreadable file during format detection: fall back to the
            # extension default.  Surface the anomaly on stderr instead of
            # failing silently (audit 3.10).
            import sys
            print(f"[WARN] {filepath}: could not read for format "
                  f"detection ({e}); using extension default",
                  file=sys.stderr)
        # Default: free format for .f90 extension files
        return False
    return True


def _strip_inline_comment(line: str) -> str:
    """Remove Fortran inline comment (!) content from a line.

    Only removes comments outside string literals and Hollerith constants.
    """
    in_string = False
    sq = ''
    ci = 0
    while ci < len(line):
        ch = line[ci]
        if in_string:
            if ch == sq:
                in_string = False
            ci += 1
        elif ch in "'\"":
            in_string = True
            sq = ch
            ci += 1
        elif ch == '!':
            return line[:ci]
        elif ch.isdigit():
            # Check for Hollerith constant: <digits>H<chars>
            # Parse the digit sequence to find how many chars follow
            digit_start = ci
            while ci < len(line) and line[ci].isdigit():
                ci += 1
            count_str = line[digit_start:ci]
            # Fixed-form Fortran treats blanks as insignificant between the
            # digit count and the H descriptor ("4 HRCOV" == "4HRCOV").
            while ci < len(line) and line[ci] in ' \t':
                ci += 1
            if ci < len(line) and line[ci] in 'Hh':
                # It's a valid Hollerith constant marker
                try:
                    count = int(count_str)
                except ValueError:
                    count = 0
                ci += 1  # skip the 'H'
                # Skip the Hollerith content (count characters)
                # without looking for ! inside them
                end = ci + count
                while ci < end and ci < len(line):
                    ci += 1
            # else: not a Hollerith, continue normally
        else:
            ci += 1
    return line



def _skip_quoted_literal(text: str, i: int) -> int:
    """Return the index just past the ``'...'``/``"..."`` literal at *i*.

    The character is data, so a comment opener inside it is not a comment;
    a doubled delimiter is an escaped delimiter, not the end.
    """
    n = len(text)
    quote = text[i]
    end = i + 1
    while end < n:
        if text[end] == quote:
            if end + 1 < n and text[end + 1] == quote:
                end += 2
                continue
            return end + 1
        end += 1
    return end


def _skip_hollerith(text: str, i: int) -> int:
    """Return the index just past a fixed-form Hollerith constant at *i*.

    ``<digits>H<chars>`` payload is data, so a comment opener inside it is not
    a comment.  Fixed-form blanks between the count and ``H`` are
    insignificant, but a digit that follows ``*`` is a CHARACTER length
    suffix, not a Hollerith marker (mirrors
    ``FortranLexer._strip_fixed_inline_comment``).  Returns the index past the
    digit run when no Hollerith marker follows.
    """
    n = len(text)
    j = i
    while j < n and text[j].isdigit():
        j += 1
    count_str = text[i:j]
    k = j
    if not (i > 0 and text[i - 1] == "*"):
        while k < n and text[k] in " \t":
            k += 1
    if k < n and text[k] in ("H", "h"):
        return k + 1 + int(count_str)
    return j


def block_comment_spans(
    text: str, *, fixed_form: bool = False, in_block_comment: bool = False,
) -> tuple[tuple[tuple[int, int], ...], bool]:
    """Return the character ranges of *text* that are ``/* ... */`` comment text.

    This is the translation-phase-3 removal (C11 6.4/3).  gfortran's ``-cpp``
    runs cpp in traditional mode (``gfortran/cpp.cc`` sets
    ``cpp_option->traditional = 1``), and cpp knows only the C comment forms —
    it never learns Fortran's ``!``.  The block comment is therefore removed
    from the physical text BEFORE the Fortran tokenizer (and before fixed-form
    column rules) ever see it, which is why this scanner is independent of
    ``!`` and of the source form's comment syntax.

    ``in_block_comment`` carries the state across physical records; the
    returned flag says whether *text* ends inside one.  A quoted literal is
    data, and in fixed form a Hollerith payload is data, so an opener inside
    them does not start a comment.  ``//`` is deliberately NOT a comment:
    Fortran has ``OPERATOR(//)`` (concatenation) and traditional cpp keeps it
    for the same reason.

    Returns ``(comment_spans, ends_in_block_comment)``.
    """
    spans: list[tuple[int, int]] = []
    n = len(text)
    i = 0
    if in_block_comment:
        terminator = text.find("*/")
        if terminator < 0:
            return (((0, n),) if n else ()), True
        spans.append((0, terminator + 2))
        i = terminator + 2
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            i = _skip_quoted_literal(text, i)
            continue
        if fixed_form and ch.isdigit():
            i = _skip_hollerith(text, i)
            continue
        if ch == "/" and text.startswith("/*", i):
            terminator = text.find("*/", i + 2)
            if terminator < 0:
                spans.append((i, n))
                return tuple(spans), True
            spans.append((i, terminator + 2))
            i = terminator + 2
            continue
        i += 1
    return tuple(spans), False


def _mask_spans(text: str, spans: tuple[tuple[int, int], ...]) -> str:
    """Return *text* with every character inside *spans* replaced by a space."""
    if not spans:
        return text
    masked = list(text)
    for start, end in spans:
        for position in range(start, end):
            masked[position] = " "
    return "".join(masked)


def _fortran_comment_spans(
    text: str, *, fixed_form: bool,
) -> tuple[tuple[int, int], ...]:
    """Return the ranges of *text* that are Fortran ``!`` comment text."""
    spans: list[tuple[int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in ("'", '"'):
            i = _skip_quoted_literal(text, i)
            continue
        if fixed_form and ch.isdigit():
            i = _skip_hollerith(text, i)
            continue
        if ch == "!":
            newline = text.find("\n", i)
            end = n if newline < 0 else newline
            spans.append((i, end))
            i = end
            continue
        i += 1
    return tuple(spans)


def _code_spans(
    length: int, comment_spans: tuple[tuple[int, int], ...],
) -> tuple[tuple[int, int], ...]:
    """Complement of the sorted, disjoint comment ranges in ``[0, length)``."""
    spans: list[tuple[int, int]] = []
    position = 0
    for start, end in comment_spans:
        if start > position:
            spans.append((position, start))
        position = max(position, end)
    if position < length:
        spans.append((position, length))
    return tuple(spans)


def comment_free_spans(
    text: str, *, fixed_form: bool = False, in_block_comment: bool = False,
    strip_block_comments: bool = True,
) -> tuple[tuple[tuple[int, int], ...], bool]:
    """Return the character ranges of *text* that are program text, not comment.

    Translation phase 3 removes comments before phase 4 performs macro
    replacement (C11 6.4/3; gfortran's ``-cpp`` runs cpp in traditional mode,
    see ``gfortran/cpp.cc`` setting ``cpp_option->traditional = 1``).  Fortran
    ``!`` is the same rule by another route (F2018 6.3.2.2: a comment is not
    part of the statement).  A macro name inside a comment is therefore not a
    macro use, and a candidate name appearing there cannot make the source
    depend on the macro universe.  Macro rescan must never scan it.

    C block comments are removed first, by ``block_comment_spans`` — the same
    authority the DAG producer uses to blank them out of the normalized text.
    The Fortran ``!`` comment is then scanned in what remains, so a ``/*``
    that cpp would strip is never mistaken for part of a ``!`` comment.

    Recognized comment forms, all skipped only outside a character literal or
    a Hollerith constant:

    * ``/* ... */`` — old-style C comment, possibly spanning physical lines.
      ``in_block_comment`` carries the state across calls; the returned flag
      says whether *text* ends inside one.
    * ``!`` to end of line — the Fortran comment.
    * ``//`` is deliberately NOT a comment: Fortran has ``OPERATOR(//)``
      (concatenation) and gfortran's traditional cpp keeps it for the same
      reason (flang: "// New style C comments are not removed, since Fortran
      has OPERATOR(//)").  Treating it as a comment would delete a real
      concatenation.

    A sentinelled directive line (``!$omp``, ``!dir$``, ...) is program text,
    not comment: it is a statement the compiler acts on, and cpp expands
    macros in it.  In fixed form a ``C``/``c``/``*`` in column 1 makes the
    whole line a comment (F77 3.3.1), exactly as the lexer reads it; ``$``
    sentinels (``c$omp``) are directives and are excluded.

    Returns ``(code_spans, ends_in_block_comment)``.
    """
    if not in_block_comment:
        if _is_sentinel_directive_line(text):
            # A sentinelled directive is a statement; cpp expands its macros.
            return ((0, len(text)),), False
        if fixed_form and _is_fixed_comment_line(text):
            return (), False
        if "!" not in text and (not strip_block_comments or "/*" not in text):
            # No comment can open on this line: every character is code.
            return (((0, len(text)),) if text else ()), False
    if strip_block_comments:
        block_spans, ends_in_block_comment = block_comment_spans(
            text, fixed_form=fixed_form, in_block_comment=in_block_comment)
    else:
        block_spans = ()
        ends_in_block_comment = False
    # Scan ``!`` only after the block comments are gone: a quote inside a
    # block comment is comment text, not the start of a literal.
    bang_spans = _fortran_comment_spans(
        _mask_spans(text, block_spans), fixed_form=fixed_form)
    return (
        _code_spans(len(text), tuple(sorted((*block_spans, *bang_spans)))),
        ends_in_block_comment,
    )


def _in_spans(offset: int, spans: tuple[tuple[int, int], ...]) -> bool:
    for start, end in spans:
        if offset < start:
            return False
        if offset < end:
            return True
    return False


def program_text_tokens(
    tokens: Tuple[SourceToken, ...],
    *,
    fixed_form: bool = False,
    in_block_comment: bool = False,
) -> Tuple[Tuple[SourceToken, ...], bool]:
    """Return the tokens in *tokens* that are program text, not comment text.

    Source-event tokens retain comments losslessly, and with external macro
    candidates active each line is lexed without coalescing — a comment line
    becomes separate word tokens (including the prose word ``function``).
    F2018 6.3.2.2: a comment is not part of a statement, so statement readers
    must drop them.  ``comment_free_spans`` is the shared comment authority.

    A token is program text when its first non-whitespace character lies in a
    code span.  Judging by the token start would keep a coalesced comment token
    whose leading blanks precede the ``!``.  Returns the kept tokens and the
    C block-comment state carried to the next line.
    """
    if not tokens:
        return (), in_block_comment
    text = "".join(token.spelling for token in tokens)
    if not in_block_comment and not line_has_comment_syntax(
            text, fixed_form=fixed_form):
        return tokens, False
    code_spans, ends_in_block_comment = comment_free_spans(
        text, fixed_form=fixed_form, in_block_comment=in_block_comment)
    if not code_spans:
        return (), ends_in_block_comment
    kept: List[SourceToken] = []
    offset = 0
    for token in tokens:
        spelling = token.spelling
        lead = 0
        while lead < len(spelling) and spelling[lead].isspace():
            lead += 1
        if lead < len(spelling) and _in_spans(offset + lead, code_spans):
            kept.append(token)
        offset += len(spelling)
    return tuple(kept), ends_in_block_comment


def program_text_events(
    source_file: SourceFile,
    *,
    fixed_form: bool = False,
) -> Iterator[Tuple[SourceEvent, Tuple[SourceToken, ...]]]:
    """Yield ``(event, program_text_tokens)`` for each text event of *source_file*.

    The block-comment state is carried across the file's text events in order.
    """
    in_block_comment = False
    for event in source_file.events:
        payload = event.payload
        if not isinstance(payload, SourceTextEvent):
            continue
        tokens, in_block_comment = program_text_tokens(
            payload.tokens,
            fixed_form=fixed_form,
            in_block_comment=in_block_comment,
        )
        yield event, tokens


def _is_cpp_directive(line: str) -> bool:
    """True when *line* is a cpp directive rather than Fortran source.

    A ``#`` in column 1 begins a directive (F2018 6.3.2 / the C
    preprocessor's own rule for Fortran), and a directive is NOT Fortran
    source: fixed-form's label/continuation columns do not apply to it, and
    the C preprocessor consumes it before the Fortran compiler ever applies
    column rules.  So it must never be truncated at column 72 and never be
    read as a continuation of the preceding line.

    LAPACK's ``*chkee`` files are the reason this exists::

        PROGRAM DCHKEE
        #if defined(_OPENMP)
              use omp_lib
        #endif
        INTEGER NMAX

    Read as Fortran, ``#if defined(_OPENMP)`` has a non-blank column 6
    (``f``), i.e. it looked like a continuation: the first six columns were
    dropped and ``fined(_OPENMP)`` was appended to the PROGRAM line.  The
    result is not a valid PROGRAM statement, so the unit degraded to the
    parser's ``implied_program`` and every declaration in the file was lost
    (``error[H007]``).  Only column 1 counts — that is where the standard
    requires the directive's ``#``, and it is what keeps this from
    misfiring on a ``#`` inside a character literal in the statement field.
    """
    return line.startswith("#")




def _is_inside_string(text: str) -> bool:
    """Check if text ends inside an open string literal.

    Tracks single-quote and double-quote state, ignoring quotes that
    belong to Hollerith constants (nH...): Hollerith content is data,
    so apostrophes inside it are not string delimiters.  Returns True if
    the last quote outside a Hollerith constant is an opening quote
    (i.e., the string is still open at the end of the text).
    """
    if "'" not in text and '"' not in text:
        return False
    in_string = False
    sq = ''
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_string:
            if ch == sq:
                # Check for escaped quote ('')
                if i + 1 < n and text[i + 1] == sq:
                    i += 2
                    continue
                in_string = False
        elif ch in "'\"":
            in_string = True
            sq = ch
        elif ch.isdigit():
            # Hollerith constant: <digits>H<chars>.  The n characters
            # following the H are data — any quotes inside them are not
            # string delimiters.  Fixed-form blanks between the digit count
            # and the H descriptor are insignificant ("4 HRCOV" == "4HRCOV").
            j = i
            while j < n and text[j].isdigit():
                j += 1
            k = j
            while k < n and text[k] in ' \t':
                k += 1
            if k < n and text[k] in 'Hh':
                try:
                    count = int(text[i:j])
                except ValueError:
                    count = 0
                i = k + 1 + count
                continue
        i += 1
    return in_string


def _is_inside_hollerith(text: str, tail_padding: int = 0) -> bool:
    """True if *text* ends inside an unterminated Hollerith constant (nH...).

    *tail_padding* trailing column-72 filler chars are excluded from the
    Hollerith content when checking completeness, so a constant whose
    remaining characters fall in the filler still counts as unterminated.
    Character literals are skipped (mirrors ``_is_inside_string``).
    """
    effective_len = len(text) - tail_padding
    i = 0
    in_string = False
    sq = ''
    while i < effective_len:
        ch = text[i]
        if in_string:
            if ch == sq:
                # Check for escaped quote ('') inside the literal
                if i + 1 < effective_len and text[i + 1] == sq:
                    i += 2
                    continue
                in_string = False
            i += 1
            continue
        if ch in "'\"":
            in_string = True
            sq = ch
            i += 1
            continue
        if ch.isdigit():
            # Fixed-form blanks between the digit count and the H descriptor
            # are insignificant ("4 HRCOV" == "4HRCOV").
            m = re.search(r'(\d+)[ \t]*[Hh]', text[i:effective_len])
            if not m:
                return False
            h_pos = i + m.end() - 1
            count = int(m.group(1))
            content_start = h_pos + 1
            content_end = content_start + count
            if effective_len < content_end:
                # Unterminated — we are still inside this Hollerith constant
                return True
            i = content_end
            continue
        i += 1
    return False



def _expand_fixed_form_tabs(line: str, fc: str, truncate_at: int = 0) -> str:
    """Expand tabs in a fixed-form line using the compiler's column rules.

    Fixed-form source treats tabs as source whitespace (not data), except
    inside string literals where a tab is a literal character in the value.
    The *effective* column of each character is what the compiler uses when
    applying the fixed-form 72-column truncation, so tabs must be expanded
    before truncation:

    - ifort:    each tab counts as a single character.
    - gfortran: a tab in columns 1-6 (the label/continuation field) advances
      the following character to column 7 (the statement field); a tab at
      column 7 or later counts as a single character.

    Tabs inside string literals are preserved as literal tab characters and
    still count toward the column position.  If *truncate_at* is non-zero,
    characters whose effective column exceeds *truncate_at* are dropped
    (fixed-form ignores columns 73+).
    """
    if '\t' not in line:
        if truncate_at and len(line) > truncate_at:
            return line[:truncate_at]
        return line
    out: List[str] = []
    col = 1
    i = 0
    n = len(line)
    in_str = False
    str_q = ''
    while i < n:
        if truncate_at and col > truncate_at:
            break
        ch = line[i]
        if ch == '\t':
            col = _expand_fixed_tab(col, fc, in_str, out)
            i += 1
        elif in_str:
            i, col, in_str = _append_fixed_string_char(
                ch, line, i, str_q, out, col)
        elif ch in "'\"":
            in_str = True
            str_q = ch
            out.append(ch)
            col += 1
            i += 1
        else:
            out.append(ch)
            col += 1
            i += 1
    return ''.join(out)


def _expand_fixed_form_tabs_mapped(
    line: str, origin_map: List[object | None], fc: str,
    truncate_at: int = 0,
) -> Tuple[str, List[object | None]]:
    """Apply the exact tab/column transform while preserving source origins."""
    if len(line) != len(origin_map):
        raise ValueError("fixed-form origin map must have one entry per character")
    if '\t' not in line:
        if truncate_at and len(line) > truncate_at:
            return line[:truncate_at], origin_map[:truncate_at]
        return line, list(origin_map)
    out: List[str] = []
    mapped: List[object | None] = []
    col = 1
    i = 0
    in_str = False
    str_q = ''
    while i < len(line):
        if truncate_at and col > truncate_at:
            break
        ch = line[i]
        source = origin_map[i]
        if ch == '\t':
            before = len(out)
            col = _expand_fixed_tab(col, fc, in_str, out)
            mapped.extend([source] * (len(out) - before))
            i += 1
        elif in_str:
            old_i = i
            i, col, in_str = _append_fixed_string_char(
                ch, line, i, str_q, out, col)
            mapped.extend(origin_map[old_i:i])
        elif ch in "'\"":
            in_str = True
            str_q = ch
            out.append(ch)
            mapped.append(source)
            col += 1
            i += 1
        else:
            out.append(ch)
            mapped.append(source)
            col += 1
            i += 1
    return ''.join(out), mapped


def _expand_fixed_tab(col: int, fc: str, in_str: bool, out: List[str]) -> int:
    """Expand one tab per the compiler's column rules; returns the new col."""
    if in_str:
        # Literal tab inside a string value: preserve the character, but
        # still count it toward the column position.
        out.append('\t')
        return 7 if fc == "gfortran" and col <= 6 else col + 1
    if fc == "gfortran" and col <= 6:
        # Tab in the label/continuation field: the following character
        # starts the statement field at column 7.
        out.append(' ' * (7 - col))
        return 7
    out.append(' ')
    return col + 1


def _append_fixed_string_char(ch: str, line: str, i: int, str_q: str,
                              out: List[str], col: int) -> Tuple[int, int, bool]:
    """Append a char inside a string literal; returns (i, col, in_str)."""
    out.append(ch)
    if ch != str_q:
        return i + 1, col + 1, True
    if i + 1 < len(line) and line[i + 1] == str_q:
        # Doubled quote: escaped quote inside a literal.
        out.append(line[i + 1])
        return i + 2, col + 2, True
    return i + 1, col + 1, False


def _merge_fixed_continuation(line: str, result: List[str], cont_char: str,
                             prev_in_string: bool, prev_pad: int, cur_pad: int,
                             prev_overflow: int, cur_overflow: int,
                             fc: str, fpp: bool,
                             result_origin_maps: List[List[object | None]] | None = None,
                             line_origin_map: List[object | None] | None = None,
                             ) -> Tuple[str, List[str], int, int]:
    """Merge one fixed-format continuation into the logical line.

    Returns ``(line, result, prev_pad, prev_overflow)`` with the
    post-merge state (result may have a new logical line appended).
    """
    if (cont_char not in (' ', '0', '\t') or prev_in_string) and result \
            and not _is_cpp_directive(result[-1]):
        # Continuation: check if previous logical line is inside a string
        # literal or a Hollerith constant.  In either case, do NOT strip
        # inline comments (!), and strip column-72 filler (ifort does not
        # preserve trailing filler spaces inside character contexts).
        inside_string = _is_inside_string(result[-1])
        inside_hollerith = _is_inside_hollerith(result[-1], prev_pad)
        stmt = line[6:]
        stmt_origins = (line_origin_map[6:]
                        if line_origin_map is not None else None)
        if not inside_string and not inside_hollerith:
            stmt = _strip_inline_comment(stmt)
            if stmt_origins is not None:
                stmt_origins = stmt_origins[:len(stmt)]
        else:
            old_previous_length = len(result[-1])
            stmt, cur_pad = _strip_cont_filler(
                result, stmt, prev_pad, cur_pad, prev_overflow,
                fc, fpp, inside_string)
            if result_origin_maps is not None:
                trimmed = old_previous_length - len(result[-1])
                if trimmed > 0:
                    del result_origin_maps[-1][-trimmed:]
            if stmt_origins is not None:
                stmt_origins = stmt_origins[:len(stmt)]
        result[-1] = result[-1] + stmt
        if result_origin_maps is not None and stmt_origins is not None:
            result_origin_maps[-1].extend(stmt_origins)
    else:
        # New logical line: strip inline comment to keep code clean — EXCEPT
        # for a sentinelled directive, whose leading `!` IS the sentinel and
        # not a comment.  `_strip_inline_comment('!$omp parallel')` returns
        # the empty string, i.e. the whole directive, which is exactly the
        # silent deletion this path exists to stop.
        if not is_omp_directive(line):
            line = _strip_inline_comment(line)
            if line_origin_map is not None:
                line_origin_map = line_origin_map[:len(line)]
        result.append(line)
        if result_origin_maps is not None:
            result_origin_maps.append(
                list(line_origin_map or [None] * len(line)))
        prev_pad = 0  # reset for new logical line
        prev_overflow = 0

    prev_pad = cur_pad
    prev_overflow = cur_overflow
    return line, result, prev_pad, prev_overflow


def _strip_cont_filler(result: List[str], stmt: str, prev_pad: int,
                       cur_pad: int, prev_overflow: int, fc: str, fpp: bool,
                       inside_string: bool) -> Tuple[str, int]:
    """Strip column-72 filler of a continued character context (ifort rules).

    Cols 73+ (sequence area) are never part of the literal value.  Filler
    handling differs by compiler: gfortran preserves it (standard F77 column
    padding); ifort strips it for continued STRING literals even with -fpp,
    and for continued Hollerith only without -fpp (Fortran_PREPROCESS OFF,
    declared via the NEEDS_NO_PREPROCESS marker).  Verified against ifort
    reference output (gap_fmt_cont_char, gap entry hollerith cases).

    Returns ``(stmt, cur_pad)``: *cur_pad* is reset to 0 once the current
    line's filler has been stripped, so the caller's ``prev_pad`` hand-off
    does not double-strip on the next continuation.
    """
    if prev_overflow > 0:
        result[-1] = result[-1][:-prev_overflow]
    if fc != "gfortran" and (not fpp or inside_string):
        if prev_pad > 0:
            result[-1] = result[-1][:-prev_pad]
        if cur_pad > 0:
            stmt = stmt[:-cur_pad]
            cur_pad = 0
    return stmt, cur_pad


def _normalize_fixed_lines(lines: List[str], fc: str) -> List[str]:
    """Expand tabs, truncate at column 72, and handle VMS ``$`` terminators."""
    _TRUNCATE_AT = _FIXED_FORM_COL_WIDTH
    processed = []
    for line in lines:
        stripped = line.rstrip('\n\r')
        # A cpp directive is opaque: it is not fixed-form source, so neither
        # tab expansion nor the column-72 truncation may touch it (see
        # _is_cpp_directive).
        if _is_cpp_directive(stripped):
            processed.append(stripped)
            continue
        had_dollar = stripped.endswith('$')
        stripped = stripped.rstrip('$')
        if had_dollar:
            processed.append(_expand_fixed_form_tabs(stripped, fc))
        else:
            processed.append(_expand_fixed_form_tabs(
                stripped, fc, truncate_at=_TRUNCATE_AT))
    while processed and processed[-1] == '':
        processed.pop()
    return processed


def _analyze_fixed_line(line: str, result: List[str]
                        ) -> Optional[Tuple[str, str, bool, int, int]]:
    """Per-line column analysis for the continuation join.

    Returns ``(line, cont_char, prev_in_string, cur_pad, cur_overflow)``
    or None when the line is blank/comment and must be skipped.  Short
    lines are padded to 7 chars (right-side) so the column-6 continuation
    marker stays in position; a line inside an open character literal is
    truncated at column 72 and padded with filler to that width (F77).
    """
    is_comment = bool(line) and line[0] in 'Cc*!'
    # An OpenMP sentinelled directive is NOT a comment (F2018 6.2), and the
    # fixed-form spellings put their sentinel exactly where this rule looks:
    # `c$omp` / `C$OMP` in column 1, `*$omp` in column 1, `!$omp` in columns
    # 1-5.  Dropping it here threw the directive away BEFORE the lexer could
    # ever see it, and the parallelism the source asked for was simply gone —
    # no error, no warning, a serial program.  It goes through the normal
    # column analysis instead, because a directive DOES continue: OpenMP's
    # fixed form writes the sentinel again on every continuation line and
    # marks the continuation in column 6 (`!$OMP PARALLEL` / `!$OMP$ PRIVATE`)
    # — unlike a cpp directive, which the C preprocessor consumes whole.
    is_omp = is_omp_directive(line)
    # A sentinel line that CARRIES a continuation marker (`C$OMP& ...`,
    # `C$OMP$ ...`) is a continuation of an OpenMP directive only when the
    # logical line before it IS one; otherwise the compiler treats it as a
    # comment and it must not attach to the preceding Fortran statement's
    # column-6 continuation slot.
    omp = omp_directive(line) if is_omp else None
    if omp is not None and omp[1]:
        prev_logical = next(
            (prev for prev in reversed(result) if not _is_cpp_directive(prev)),
            None)
        if prev_logical is None or not is_omp_directive(prev_logical):
            return None
    if len(line) < 7:
        line = line.ljust(7)
    prev_in_string = _is_inside_string(result[-1]) if result else False
    check_line = line[:_FIXED_FORM_COL_WIDTH] if prev_in_string else line
    if check_line.rstrip(' ') == '':
        return None
    if is_comment and not is_omp:
        return None
    orig_len = len(line)
    if prev_in_string and len(line) > _FIXED_FORM_COL_WIDTH:
        line = line[:_FIXED_FORM_COL_WIDTH]
        cur_overflow = 0  # already excluded from the content
    else:
        cur_overflow = max(0, orig_len - _FIXED_FORM_COL_WIDTH)
    in_string_now = _is_inside_string(line)
    inside_hollerith_now = _is_inside_hollerith(line)
    fill = prev_in_string or in_string_now or inside_hollerith_now
    if fill and len(line) < _FIXED_FORM_COL_WIDTH:
        line = line + ' ' * (_FIXED_FORM_COL_WIDTH - len(line))
    cur_pad = max(0, _FIXED_FORM_COL_WIDTH - orig_len) if fill else 0
    cont_char = line[5]
    return line, cont_char, prev_in_string, cur_pad, cur_overflow


def _join_fixed_format(lines: List[str], fc: str = "gfortran",
                       fpp: bool = True) -> List[str]:
    """Join fixed-format Fortran continuation lines.

    *fc*: gfortran preserves column-72 trailing spaces inside continued
    string literals (standard F77); ifort strips them without ``-fpp``.
    *fpp*: with -fpp (default) ifort rewrites the filler of a continued
    character context as a ``$`` marker that participates in the value.

    Returns logical lines with 6-column padding preserved.  Columns 73+ are
    truncated; non-blank col-6 marks a continuation; outside a character
    literal a fragment joins DIRECTLY (no filler, so split identifiers
    rejoin — RDI+US → RDIUS); inside an open character literal each line
    contributes cols 7-72 including filler, and a line ending inside an
    open literal forces the next non-blank/comment line to continue.
    Blank and comment lines are skipped without breaking the chain.
    """
    return _join_fixed_format_core(lines, fc, fpp, None)[0]


def _join_fixed_format_mapped(
    lines: List[str], origin_maps: List[List[object | None]],
    fc: str = "gfortran", fpp: bool = True,
) -> Tuple[List[str], List[List[object | None]]]:
    """Run the legacy fixed-form normalizer with character provenance."""
    if len(lines) != len(origin_maps):
        raise ValueError("fixed-form text and origin-map line counts differ")
    for line, origin_map in zip(lines, origin_maps, strict=True):
        if len(line) != len(origin_map):
            raise ValueError("fixed-form origin map must match physical line width")
    return _join_fixed_format_core(lines, fc, fpp, origin_maps)


def _normalize_fixed_lines_mapped(
    lines: List[str], origin_maps: List[List[object | None]], fc: str,
) -> Tuple[List[str], List[List[object | None]]]:
    processed: List[str] = []
    processed_maps: List[List[object | None]] = []
    for line, origin_map in zip(lines, origin_maps, strict=True):
        stripped = line.rstrip('\n\r')
        map_end = len(stripped)
        source_map = origin_map[:map_end]
        if _is_cpp_directive(stripped):
            processed.append(stripped)
            processed_maps.append(source_map)
            continue
        had_dollar = stripped.endswith('$')
        if had_dollar:
            stripped = stripped.rstrip('$')
            source_map = source_map[:len(stripped)]
            normalized, mapped = _expand_fixed_form_tabs_mapped(
                stripped, source_map, fc)
        else:
            normalized, mapped = _expand_fixed_form_tabs_mapped(
                stripped, source_map, fc, _FIXED_FORM_COL_WIDTH)
        processed.append(normalized)
        processed_maps.append(mapped)
    while processed and processed[-1] == '':
        processed.pop()
        processed_maps.pop()
    return processed, processed_maps


def _join_fixed_format_core(
    lines: List[str], fc: str, fpp: bool,
    origin_maps: List[List[object | None]] | None,
) -> Tuple[List[str], List[List[object | None]]]:
    physical_end_sources: List[object | None] | None = None
    if origin_maps is not None:
        physical_end_sources = []
        for line, origin_map in zip(lines, origin_maps, strict=True):
            content_end = len(line.rstrip("\n\r"))
            physical_end_sources.append(
                origin_map[content_end] if content_end < len(origin_map)
                else None)
    if origin_maps is None:
        processed = _normalize_fixed_lines(lines, fc)
        processed_maps = None
    else:
        processed, processed_maps = _normalize_fixed_lines_mapped(
            lines, origin_maps, fc)
    result: List[str] = []
    result_maps: List[List[object | None]] = []
    result_end_sources: List[object | None] = []
    prev_pad = 0  # padding added to the PREVIOUS physical line (72 - orig_len)
    prev_overflow = 0  # chars past col 72 kept from the PREVIOUS physical line
    for line_index, line in enumerate(processed):
        line_map = (processed_maps[line_index]
                    if processed_maps is not None else None)
        # A cpp directive stands on its own and terminates the continuation
        # chain (see _is_cpp_directive).  It is emitted verbatim, and it must
        # not become the merge target for the line that follows — hence the
        # explicit clear of the pending filler state rather than the
        # None-return the blank/comment path uses (that path SKIPS the line;
        # a directive has to survive).
        end_source = (physical_end_sources[line_index]
                      if physical_end_sources is not None
                      and line_index < len(physical_end_sources) else None)
        if _is_cpp_directive(line):
            result.append(line)
            if line_map is not None:
                result_maps.append(list(line_map))
                result_end_sources.append(end_source)
            prev_pad = 0
            prev_overflow = 0
            continue
        analyzed = _analyze_fixed_line(line, result)
        if analyzed is None:
            continue
        line, cont_char, prev_in_string, cur_pad, cur_overflow = analyzed
        if line_map is not None:
            line_map = line_map[:len(line)] + [None] * max(0, len(line) - len(line_map))
        result_count_before = len(result)
        line, result, prev_pad, prev_overflow = _merge_fixed_continuation(
            line, result, cont_char, prev_in_string,
            prev_pad, cur_pad, prev_overflow, cur_overflow, fc, fpp,
            result_maps if line_map is not None else None, line_map)
        if line_map is not None:
            if len(result) > result_count_before:
                result_end_sources.append(end_source)
            elif result_end_sources:
                result_end_sources[-1] = end_source

    final: List[str] = []
    final_maps: List[List[object | None]] = []
    for index, line in enumerate(result):
        stripped = line.rstrip(chr(36))
        final.append(stripped + '\n')
        if processed_maps is not None:
            mapped = result_maps[index][:len(stripped)]
            mapped.append(result_end_sources[index]
                          if index < len(result_end_sources) else None)
            final_maps.append(mapped)
    return final, final_maps


@dataclass(frozen=True, slots=True)
class MappedFixedLogicalLine:
    text: str
    character_sources: Tuple[SourceToken | None, ...]


@dataclass(frozen=True, slots=True)
class FixedFormNormalizationResult:
    guard: GuardID
    lines: Tuple[MappedFixedLogicalLine, ...]


@dataclass(frozen=True, slots=True)
class FixedFormNormalizerState:
    """Immutable pending fixed-form lines for one guarded source path."""

    guard: GuardID
    fc: str = "gfortran"
    fpp: bool = True
    pending_lines: Tuple[Tuple[SourceToken, ...], ...] = ()
    completed_lines: Tuple[MappedFixedLogicalLine, ...] = ()
    continuation_prefix_emitted: bool = False

    def fork(self, guard: GuardID) -> FixedFormNormalizerState:
        """Fork continuation state without sharing a mutable line buffer."""
        return FixedFormNormalizerState(
            guard, self.fc, self.fpp, self.pending_lines, self.completed_lines,
            self.continuation_prefix_emitted)

    def feed(
        self, tokens: Tuple[SourceToken, ...], *,
        allow_statement_flush: bool = True,
    ) -> FixedFormNormalizerState:
        text = "".join(token.spelling for token in tokens)
        raw = text.rstrip("\r\n")
        if _is_cpp_directive(raw):
            flushed = self._flush_pending()
            source_map = tuple(token for token in tokens
                               for _character in token.spelling)
            directive = MappedFixedLogicalLine(text, source_map)
            return FixedFormNormalizerState(
                self.guard, self.fc, self.fpp, (),
                (*self.completed_lines, *flushed, directive))
        if allow_statement_flush and len(self.pending_lines) >= 8 and raw.strip():
            is_omp = is_omp_directive(raw)
            is_comment = (raw[0] in "Cc*!" or raw.lstrip().startswith("!")) and not is_omp
            if not is_comment:
                exp = _expand_fixed_form_tabs(raw, self.fc)
                if len(exp) < 6 or exp[5] in (" ", "0"):
                    flushed = self._flush_pending()
                    return FixedFormNormalizerState(
                        self.guard, self.fc, self.fpp,
                        (tokens,), (*self.completed_lines, *flushed), False)
        return FixedFormNormalizerState(
            self.guard, self.fc, self.fpp,
            (*self.pending_lines, tokens), self.completed_lines,
            self.continuation_prefix_emitted)

    def finish(self) -> FixedFormNormalizationResult:
        return FixedFormNormalizationResult(
            self.guard, (*self.completed_lines, *self._flush_pending()))

    def _flush_pending(self) -> Tuple[MappedFixedLogicalLine, ...]:
        if not self.pending_lines:
            return ()
        physical_text = ["".join(token.spelling for token in line)
                         for line in self.pending_lines]
        physical_sources: List[List[object | None]] = [
            [token for token in line for _character in token.spelling]
            for line in self.pending_lines
        ]
        if self.continuation_prefix_emitted:
            for index, line in enumerate(physical_text):
                stripped = line.lstrip()
                if not stripped or line.startswith(("C", "c", "*", "!", "#")):
                    continue
                padded = line.ljust(6)
                marker = padded[5]
                if marker not in (" ", "0", "\t"):
                    physical_text[index] = padded[:5] + " " + padded[6:]
                break
        normalized, source_maps = _join_fixed_format_mapped(
            physical_text, physical_sources, fc=self.fc, fpp=self.fpp)
        return tuple(MappedFixedLogicalLine(
            text, tuple(cast(SourceToken | None, source)
                        for source in source_map))
                     for text, source_map in zip(
                         normalized, source_maps, strict=True))

    @staticmethod
    def merge_identical(
        states: Tuple[FixedFormNormalizerState, ...], arena: GuardArena,
    ) -> Tuple[FixedFormNormalizerState, ...]:
        """OR guards only when the complete normalization states match."""
        merged: Dict[
            Tuple[str, bool, bool, Tuple[Tuple[SourceToken, ...], ...],
                  Tuple[MappedFixedLogicalLine, ...]], GuardID,
        ] = {}
        for state in states:
            key = (state.fc, state.fpp,
                   state.continuation_prefix_emitted,
                   state.pending_lines, state.completed_lines)
            previous = merged.get(key)
            merged[key] = (state.guard if previous is None
                           else arena.or_(previous, state.guard))
        return tuple(FixedFormNormalizerState(
            guard, fc, fpp, pending, completed, continuation_prefix_emitted)
                     for (fc, fpp, continuation_prefix_emitted, pending,
                          completed), guard in merged.items())


@dataclass(frozen=True, slots=True)
class MappedFreeLogicalLine:
    text: str
    character_sources: Tuple[SourceToken | None, ...]


@dataclass(frozen=True, slots=True)
class FreeFormNormalizationResult:
    guard: GuardID
    lines: Tuple[MappedFreeLogicalLine, ...]


@dataclass(frozen=True, slots=True)
class FreeFormNormalizerState:
    """Immutable free-form continuation state for one guarded source path."""

    guard: GuardID
    pending_text: str = ""
    pending_sources: Tuple[SourceToken | None, ...] = ()
    completed_lines: Tuple[MappedFreeLogicalLine, ...] = ()

    def fork(self, guard: GuardID) -> FreeFormNormalizerState:
        return FreeFormNormalizerState(
            guard, self.pending_text, self.pending_sources, self.completed_lines)

    def feed(self, tokens: Tuple[SourceToken, ...]) -> FreeFormNormalizerState:
        physical_text = "".join(token.spelling for token in tokens)
        raw_line = physical_text.rstrip("\r\n")
        physical_map = tuple(token for token in tokens
                             for _character in token.spelling)
        source_map = physical_map[:len(raw_line)]
        line_ending_sources = physical_map[len(raw_line):]
        stripped = raw_line.strip()

        # Match the free-form lexer: blank and whole-line comment records do
        # not end an in-flight continuation. Sentinels and CPP directives
        # remain separate records and likewise leave the statement buffer
        # untouched.
        if not stripped or stripped.startswith("!") and not is_omp_directive(raw_line):
            return self
        if stripped.startswith("#") or is_omp_directive(raw_line):
            line = MappedFreeLogicalLine(physical_text, physical_map)
            return FreeFormNormalizerState(
                self.guard, self.pending_text, self.pending_sources,
                (*self.completed_lines, line))

        left = len(raw_line) - len(raw_line.lstrip())
        right = len(raw_line.rstrip())
        stripped_sources = source_map[left:right]
        lexer = FortranLexer("", free_format=True)
        in_string, quote = lexer._string_state_at_end(self.pending_text)
        cleaned = lexer._remove_inline_comments(stripped, in_string, quote)
        cleaned_sources = stripped_sources[:len(cleaned)]

        trailing_ampersand = cleaned.endswith("&")
        if stripped.startswith("&"):
            cleaned = cleaned[1:]
            cleaned_sources = cleaned_sources[1:]
        if trailing_ampersand:
            cleaned = cleaned[:-1]
            cleaned_sources = cleaned_sources[:-1]

        combined_text = self.pending_text + cleaned
        combined_sources = (*self.pending_sources, *cleaned_sources)
        if trailing_ampersand:
            return FreeFormNormalizerState(
                self.guard, combined_text, combined_sources, self.completed_lines)

        line = MappedFreeLogicalLine(
            combined_text + "\n",
            (*combined_sources,
             line_ending_sources[-1] if line_ending_sources else None))
        return FreeFormNormalizerState(
            self.guard, "", (), (*self.completed_lines, line))

    def finish(self) -> FreeFormNormalizationResult:
        lines = self.completed_lines
        if self.pending_text:
            lines = (*lines, MappedFreeLogicalLine(
                self.pending_text + "\n", (*self.pending_sources, None)))
        return FreeFormNormalizationResult(self.guard, lines)

    @staticmethod
    def merge_identical(
        states: Tuple[FreeFormNormalizerState, ...], arena: GuardArena,
    ) -> Tuple[FreeFormNormalizerState, ...]:
        """Merge only arms with equal pending text, origins, and output."""
        merged: Dict[
            Tuple[str, Tuple[SourceToken | None, ...],
                  Tuple[MappedFreeLogicalLine, ...]], GuardID,
        ] = {}
        for state in states:
            key = (state.pending_text, state.pending_sources, state.completed_lines)
            previous = merged.get(key)
            merged[key] = (state.guard if previous is None
                           else arena.or_(previous, state.guard))
        return tuple(FreeFormNormalizerState(guard, pending_text, pending_sources,
                                             completed)
                     for (pending_text, pending_sources, completed), guard
                     in merged.items())




