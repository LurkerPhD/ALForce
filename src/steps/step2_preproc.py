#!/usr/bin/env python3
"""
Step 2: PREPROCESS — Fortran source preprocessing.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
from __future__ import annotations

import sys
import os
import re
import subprocess

import argparse
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple, cast
from src.pipeline_utils import read_json, write_json, setup_logging
from src.compile_commands import FileCompileFlags
from src.lexer.lexer import FortranLexer, is_omp_directive
from src.hir import branch_scope
from src.hir.guards import GuardArena
from src.hir.semantic_values import GuardID
from src.hir.source_model import SourceToken


_FIXED_FORM_COL_WIDTH = 72  # F77 fixed-format code field width (columns 1-72)

#: How many macro-expansion passes to run before giving up.  A body that
#: names another macro needs more than one; a self-referential one never
#: settles, and this is what stops it (see :func:`_expand_macros`).
_MACRO_EXPANSION_PASSES = 12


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



def _is_fixed_format(filepath: str) -> bool:
    """Determine if a Fortran file uses fixed format based on extension and content."""
    import os
    ext = os.path.splitext(filepath)[1].lower()
    # .f90, .f95, .f03, .f08, .F90 etc are free format by default
    if ext in {'.f90', '.f95', '.f03', '.f08',
               '.F90', '.F95', '.F03', '.F08'}:
        # Heuristic: check if the file uses fixed-format comment lines
        # (c or C in column 1). Some .f90 files (e.g., DEC STRUCTURE
        # examples) use fixed-format layout despite the .f90 extension.
        # Exclude Fortran keywords that start with c/C to avoid false
        # positives.  Extract the leading alphabetic stem from the
        # first token so that e.g. ``complex(kind=8),`` is recognised
        # as the keyword COMPLEX rather than as a comment marker.
        #
        # CLASS is the tenth such keyword: a free-format ``.f90`` may open a
        # statement with it in column 1 (``class(t), allocatable :: a``),
        # and reading that line as a fixed-format comment truncated the file
        # at the construct — the module before it was re-lexed as an implied
        # program's declarations and the conversion died on a variable of
        # base ``TYPE`` (gfortran.dg/class_35.f90).
        _FORT_C_KEYWORDS = {'CONTAINS', 'CALL', 'COMMON', 'COMPLEX', 'CHARACTER',
                            'CLASS', 'CYCLE', 'CLOSE', 'CONTINUE', 'CASE'}
        _FORT_C_CONSTRUCTS = {'DO', 'IF', 'SELECT', 'WHERE', 'FORALL',
                              'INTERFACE', 'BLOCK', 'ASSOCIATE', 'TYPE'}
        try:
            with open(filepath, 'r', encoding='utf-8', errors='surrogateescape') as f:
                for line in f:
                    stripped = line.rstrip('\n\r')
                    if stripped and stripped[0] in 'Cc*':
                        word = stripped.split()[0].upper() if stripped.split() else ''
                        # Extract only the leading alphabetic stem so that
                        # ``COMPLEX(KIND=8),`` is reduced to ``COMPLEX``.
                        stem = re.match(r'[A-Z_]+', word)
                        keyword = stem.group(0) if stem else word
                        # ``name:DO`` / ``name:IF`` with no whitespace is a
                        # free-form construct label, not a fixed-format
                        # comment whose leading C happens to be a construct
                        # name (``check:DO`` → word == 'check:DO').
                        if ':' in word:
                            tail = word.split(':', 1)[1]
                            if tail and tail.split('(', 1)[0] in _FORT_C_CONSTRUCTS:
                                continue
                        # ``check: do`` — the construct keyword is the NEXT
                        # whitespace-separated token.
                        tokens = stripped.split()
                        if len(tokens) >= 2 and tokens[0].endswith(':'):
                            next_tok = tokens[1].split('(', 1)[0].upper()
                            if next_tok in _FORT_C_CONSTRUCTS:
                                continue
                        # The marker is only a COMMENT when what follows it is
                        # comment TEXT.  A free-form STATEMENT may open with a
                        # variable named ``c`` in column 1, and then what
                        # follows the name is the statement's own operator:
                        # ``c = "BLUBB"`` is an assignment, not a fixed-format
                        # comment.  Reading it as one dropped the line AND
                        # switched the whole file to fixed format, which then
                        # ate six columns off every following line — the
                        # module's body came out as ``te(c(-1:n-2))cate(c)``
                        # (measured: gap_dg_pr15324, whose conversion produced
                        # no HIR units at all).
                        _after_marker = stripped[1:]
                        if re.match(r"\s*(=|\(|%|,|::|=>)",
                                    _after_marker):
                            continue
                        if keyword not in _FORT_C_KEYWORDS:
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


def _is_inside_string(text: str) -> bool:
    """Check if text ends inside an open string literal.

    Tracks single-quote and double-quote state, ignoring quotes that
    belong to Hollerith constants (nH...): Hollerith content is data,
    so apostrophes inside it are not string delimiters.  Returns True if
    the last quote outside a Hollerith constant is an opening quote
    (i.e., the string is still open at the end of the text).
    """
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
    if origin_maps is None:
        processed = _normalize_fixed_lines(lines, fc)
        processed_maps = None
    else:
        processed, processed_maps = _normalize_fixed_lines_mapped(
            lines, origin_maps, fc)
    result: List[str] = []
    result_maps: List[List[object | None]] = []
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
        if _is_cpp_directive(line):
            result.append(line)
            if line_map is not None:
                result_maps.append(list(line_map))
            prev_pad = 0
            prev_overflow = 0
            continue
        analyzed = _analyze_fixed_line(line, result)
        if analyzed is None:
            continue
        line, cont_char, prev_in_string, cur_pad, cur_overflow = analyzed
        if line_map is not None:
            line_map = line_map[:len(line)] + [None] * max(0, len(line) - len(line_map))
        line, result, prev_pad, prev_overflow = _merge_fixed_continuation(
            line, result, cont_char, prev_in_string,
            prev_pad, cur_pad, prev_overflow, cur_overflow, fc, fpp,
            result_maps if line_map is not None else None, line_map)

    final: List[str] = []
    final_maps: List[List[object | None]] = []
    for index, line in enumerate(result):
        stripped = line.rstrip(chr(36))
        final.append(stripped + '\n')
        if processed_maps is not None:
            mapped = result_maps[index][:len(stripped)]
            mapped.append(None)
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

    def fork(self, guard: GuardID) -> FixedFormNormalizerState:
        """Fork continuation state without sharing a mutable line buffer."""
        return FixedFormNormalizerState(
            guard, self.fc, self.fpp, self.pending_lines, self.completed_lines)

    def feed(self, tokens: Tuple[SourceToken, ...]) -> FixedFormNormalizerState:
        text = "".join(token.spelling for token in tokens)
        if not _is_cpp_directive(text.rstrip("\r\n")):
            return FixedFormNormalizerState(
                self.guard, self.fc, self.fpp,
                (*self.pending_lines, tokens), self.completed_lines)
        flushed = self._flush_pending()
        source_map = tuple(token for token in tokens
                           for _character in token.spelling)
        directive = MappedFixedLogicalLine(text, source_map)
        return FixedFormNormalizerState(
            self.guard, self.fc, self.fpp, (),
            (*self.completed_lines, *flushed, directive))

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
            Tuple[str, bool, Tuple[Tuple[SourceToken, ...], ...],
                  Tuple[MappedFixedLogicalLine, ...]], GuardID,
        ] = {}
        for state in states:
            key = (state.fc, state.fpp,
                   state.pending_lines, state.completed_lines)
            previous = merged.get(key)
            merged[key] = (state.guard if previous is None
                           else arena.or_(previous, state.guard))
        return tuple(FixedFormNormalizerState(
            guard, fc, fpp, pending, completed)
                     for (fc, fpp, pending, completed), guard in merged.items())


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




def _extract_quoted_filename(text: str) -> Optional[str]:
    """Extract the quoted file name from an include directive's tail.

    Handles both single and double quotes (``'file'`` / ``"file"``).
    """
    for q in ("'", '"'):
        if q in text:
            parts = text.split(q)
            if len(parts) >= 3:
                return parts[1]
    return None


def _parse_include_line(line: str) -> Optional[Tuple[str, bool]]:
    """Parse an INCLUDE / #include directive line.

    Returns ``(filename, search_source_dir)`` or None when the line is
    not an include directive.  ``search_source_dir`` is True for the
    Fortran ``INCLUDE 'file'`` statement and the cpp quoted
    ``#include "file"`` form (search the source file's directory first,
    then the include dirs); False for the cpp angle-bracket
    ``#include <file>`` form (include dirs only, mirroring the C
    preprocessor).  ``#include`` must be expanded at preprocessing time
    because the included file holds Fortran code — passing it through to
    the generated C++ (as the other ``#`` directives are) would make g++
    compile Fortran syntax and duplicate MAIN__/main units.
    """
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.upper().startswith("INCLUDE "):
        # Fortran INCLUDE statement: file name is a quoted character
        # constant (single or double quotes).
        fname = _extract_quoted_filename(stripped[8:].strip())
        return (fname, True) if fname else None
    if stripped.startswith("#"):
        # C preprocessor directive — only the #include form is expanded
        # here; #ifdef/#define/... stay verbatim for the C++ compiler.
        rest = stripped[1:].lstrip()
        if not rest.upper().startswith("INCLUDE"):
            return None
        rest = rest[len("INCLUDE"):].strip()
        if not rest:
            return None
        if rest.startswith("<"):
            end = rest.find(">")
            if end <= 0:
                return None
            fname = rest[1:end].strip()
            return (fname, False) if fname else None
        fname = _extract_quoted_filename(rest)
        return (fname, True) if fname else None
    return None


def _resolve_include_line(line: str, source_dir: str, include_dirs: List[str]) -> Optional[str]:
    """Resolve an INCLUDE / #include line to the full path of the included file.

    Returns the resolved path as a string, or None if not found.
    """
    parsed = _parse_include_line(line)
    if parsed is None:
        return None
    fname, search_source_dir = parsed

    # Search order: source dir first (Fortran INCLUDE and cpp quoted
    # #include), then include dirs.  The preprocess_file entry point puts
    # the source file's own directory at the head of include_dirs, so the
    # angle-bracket form (include dirs only, mirroring the C preprocessor)
    # still resolves sibling files — matching the real build, where the
    # Fortran compiler's include path covers the source directory.
    candidates = []
    if search_source_dir:
        candidates.append(os.path.join(source_dir, fname))
    for d in include_dirs:
        candidates.append(os.path.join(d, fname))

    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None



def _macro_table_from_source(text: str) -> Set[str]:
    """The macro NAMES *text* itself declares via ``#define``.

    The expansion is restricted to these, and that restriction is what makes
    it safe.  The compiler's macro dump (see :func:`_active_macros`) also
    lists every built-in it defines — ``linux``, ``unix``, ``i386`` — and
    those are ordinary identifiers in Fortran: expanding them would rewrite a
    variable named ``linux`` into ``1``.  A name the source declares is one
    the author asked the preprocessor to substitute.
    """
    names: Set[str] = set()
    for line in text.split("\n"):
        stripped = line.lstrip()
        if not stripped.startswith("#"):
            continue
        m = re.match(r'#\s*define\s+([A-Za-z_]\w*)', stripped)
        if m:
            names.add(m.group(1))
    return names


def _active_macros(filepath: str, fc: str, defines: List[str],
                   include_dirs: List[str]) -> Dict[str, Tuple[Optional[List[str]], str]]:
    """The macros this file's OWN build had in force, from the compiler.

    ``-E -dM`` prints the macro table as it stands at the end of the
    translation unit, which is precisely the question being asked: the
    compiler has already evaluated the ``#ifdef``s around each ``#define``,
    so a macro defined inside a branch this build did not take is simply
    absent, and one defined differently per branch arrives with the branch's
    own body.

    Reading it from the compiler rather than evaluating the conditions here
    is what keeps the two from disagreeing: the branch THIS build selected is
    the branch the preprocessor is asked about, and the answer is the one the
    build itself used.  (Measured on 016: ``json_macros.inc`` defines
    ``MAYBEWRAP(PROCEDURE)`` as ``PROCEDURE , wrap_/**/PROCEDURE`` under
    ``USE_UCS4`` and as plain ``PROCEDURE`` otherwise; with the corpus's own
    ``-DINT32 -DREAL64`` the dump returns the plain one.)

    Returns ``{name: (params, body)}`` — *params* is ``None`` for an
    object-like macro and a (possibly empty) list for a function-like one.
    An empty result means "no table", and the caller then leaves the text
    alone rather than guessing.
    """
    # ``-dM`` is gcc's/gfortran's spelling; another driver's macro dump has
    # not been measured, so this is asserted rather than assumed.  The driver
    # NAMED is tried first — for a corpus that is the compiler its build ran,
    # whose predefines decide the branches.  When that driver is not
    # installed, the one that IS here is what will preprocess this text, so
    # it is asked instead; with neither, there is no table and no expansion.
    import shutil
    driver = fc if 'gfortran' in os.path.basename(fc).lower() else ''
    if not driver or not shutil.which(fc):
        driver = 'gfortran' if shutil.which('gfortran') else ''
    if not driver:
        return {}
    cmd = [driver, '-cpp', '-E', '-dM']
    cmd += list(defines)
    cmd += [f'-I{d}' for d in include_dirs]
    cmd.append(filepath)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[WARN] {filepath}: macro table unavailable ({e}); "
              f"directives left as written", file=sys.stderr)
        return {}
    if proc.returncode != 0:
        return {}
    table: Dict[str, Tuple[Optional[List[str]], str]] = {}
    for line in proc.stdout.split("\n"):
        if not line.startswith("#define "):
            continue
        m = re.match(r'#define\s+([A-Za-z_]\w*)(\(([^)]*)\))?\s?(.*)$',
                     line, re.S)
        if not m:
            continue
        name, params, body = m.group(1), m.group(3), m.group(4)
        if params is None:
            table[name] = (None, body)
        else:
            names = [p.strip() for p in params.split(',') if p.strip()]
            table[name] = (names, body)
    return table


def _expand_macros_once(text: str,
                        table: Dict[str, Tuple[Optional[List[str]], str]]
                        ) -> Tuple[str, bool]:
    """One expansion pass over *text*; ``(new_text, changed)``.

    Directives, comments and string literals are stepped over rather than
    rewritten: a ``#define`` line is the macro's own text, and an occurrence
    inside a literal or a comment is not a use.  That is the whole reason
    this is a scanner and not ``str.replace`` — ``replace`` would rewrite
    ``'MAYBEWRAP'`` in a string and the macro's own definition line.
    """
    out: List[str] = []
    changed = False
    for line in text.split("\n"):
        if _is_cpp_directive(line.lstrip()):
            out.append(line)
            continue
        rebuilt, hit = _expand_line(line, table)
        changed = changed or hit
        out.append(rebuilt)
    return "\n".join(out), changed


def _expand_line(line: str,
                 table: Dict[str, Tuple[Optional[List[str]], str]]
                 ) -> Tuple[str, bool]:
    """Expand macro uses in one non-directive line."""
    out: List[str] = []
    i = 0
    n = len(line)
    changed = False
    while i < n:
        ch = line[i]
        if ch in "'\"":
            j = i + 1
            while j < n:
                if line[j] == ch:
                    if j + 1 < n and line[j + 1] == ch:
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(line[i:j])
            i = j
            continue
        if ch == '!':
            out.append(line[i:])
            break
        if ch.isalpha() or ch == '_':
            j = i
            while j < n and (line[j].isalnum() or line[j] == '_'):
                j += 1
            name = line[i:j]
            if name not in table:
                out.append(name)
                i = j
                continue
            params, body = table[name]
            if params is None:
                out.append(body)
                changed = True
                i = j
                continue
            # Function-like: a use is the name followed by ``(``.
            k = j
            while k < n and line[k] in ' \t':
                k += 1
            if k >= n or line[k] != '(':
                out.append(name)
                i = j
                continue
            args, end = _read_macro_args(line, k)
            if args is None:
                out.append(name)
                i = j
                continue
            out.append(_substitute(params, args, body))
            changed = True
            i = end
            continue
        out.append(ch)
        i += 1
    return ''.join(out), changed


def _read_macro_args(line: str, open_at: int) -> Tuple[Optional[List[str]], int]:
    """The comma-separated arguments of a use starting at ``line[open_at]``.

    Returns ``(args, index_after_close)``, or ``(None, ...)`` when the
    parentheses do not balance on this line — a use spanning a fixed-form
    continuation is left alone rather than half-consumed.
    """
    depth = 0
    args: List[str] = []
    cur: List[str] = []
    i = open_at
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in "'\"":
            q = ch
            cur.append(ch)
            i += 1
            while i < n:
                cur.append(line[i])
                if line[i] == q:
                    if i + 1 < n and line[i + 1] == q:
                        cur.append(line[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == '(':
            depth += 1
            if depth == 1:
                i += 1
                continue
        elif ch == ')':
            depth -= 1
            if depth == 0:
                args.append(''.join(cur))
                return args, i + 1
        elif ch == ',' and depth == 1:
            args.append(''.join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    return None, open_at


def _substitute(params: List[str], args: List[str], body: str) -> str:
    """*body* with each parameter replaced by its argument, token-wise."""
    if not params:
        return body
    mapping = dict(zip(params, args))
    out: List[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch.isalpha() or ch == '_':
            j = i
            while j < n and (body[j].isalnum() or body[j] == '_'):
                j += 1
            tok = body[i:j]
            out.append(mapping.get(tok, tok))
            i = j
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _expand_macros(text: str, table: Dict[str, Tuple[Optional[List[str]], str]]
                   ) -> str:
    """Expand *text* to a fixed point (bounded by :data:`_MACRO_EXPANSION_PASSES`).

    A body may name another macro, and a macro may be defined in terms of
    itself; the bound is what turns the second case into a stop rather than a
    hang, and a fixed point is what stops the first one early.
    """
    for _ in range(_MACRO_EXPANSION_PASSES):
        text, changed = _expand_macros_once(text, table)
        if not changed:
            break
    return text


def _inline_includes(text: str, filepath: str,
                     include_dirs: List[str]) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """Resolve and inline INCLUDE directives in preprocessed text.

    Nested includes are expanded recursively (a .inc may itself
    ``INCLUDE``/#include another file) with a chain-based cycle guard —
    the C preprocessor's nested-``#include`` semantics are the authority.
    The previous single-level pass left an inner directive verbatim in the
    preprocessed text (gap_preproc_nested_include).

    An include directive that cannot be resolved at conversion time is
    handled by directive kind:

    - a C-preprocessor ``#include`` is a CONVERSION ERROR.  A Fortran
      ``#include`` carries Fortran code that must be inlined for the
      translation to be complete; an unresolvable one means the include
      path is misconfigured (the original Fortran build compiles only
      because its ``-I`` resolves the file).  Silently dropping it would
      emit a ``.cpp`` that calls undefined symbols (MYSTRAN
      PRINT_BUILD_INFO BUILD_FAIL).  The unresolved directive is recorded
      in ``unresolved_includes`` so the file is marked conversion-FAILED
      instead of silently producing a broken translation unit.
    - a Fortran ``INCLUDE`` statement is KEPT verbatim: it is a language
      construct the parser/semantic layer must still see.

    Returns (new_text, included_file_infos, unresolved_includes) where
    included_file_infos is a list of dicts with keys: included_path,
    resolved_path; unresolved_includes is a list of the raw directive lines
    that could not be resolved.
    """
    source_dir = os.path.dirname(os.path.abspath(filepath))
    # One entry per INCLUDE that was expanded: ``resolved_path`` plus the
    # included text on success, or ``error`` when the file could not be read
    # (see the directive-kind rules below).  Its value type is therefore the
    # union of those, not the ``Dict[str, str]`` a uniform reading suggests.
    resolved: List[Dict[str, Any]] = []
    unresolved: List[str] = []

    def _inline_lines(lines: List[str], chain: Set[str]) -> List[str]:
        out: List[str] = []
        for line in lines:
            if _parse_include_line(line) is None:
                # Not an include directive (INCLUDE statement or cpp
                # #include) — keep the line verbatim.
                out.append(line)
                continue
            inc_path = _resolve_include_line(line, source_dir, include_dirs)
            if not inc_path:
                if line.lstrip().startswith("#"):
                    # Unresolvable cpp #include — conversion error (the
                    # original Fortran build's -I would resolve it).
                    unresolved.append(line.strip())
                    continue
                # Unresolvable Fortran INCLUDE statement — keep verbatim.
                out.append(line)
                continue
            abs_inc = os.path.abspath(inc_path)
            if abs_inc in chain:
                # include cycle (A includes B includes A) — stop; keep the
                # directive rather than loop forever.
                out.append(line)
                continue
            try:
                with open(inc_path, "r", encoding="utf-8", errors="surrogateescape") as f:
                    inc_text = f.read()
                # Normalize line endings
                inc_text = inc_text.replace("\r\n", "\n").replace("\r", "\n")
                resolved.append({
                    "resolved_path": inc_path,
                    "content": inc_text,
                })
                inc_lines = inc_text.split("\n")
                # Strip trailing empty line from inc_lines (the file may or may not
                # end with a newline — the split produces a trailing '' for files
                # that end with '\n')
                if inc_lines and inc_lines[-1] == '':
                    inc_lines = inc_lines[:-1]
                out.extend(_inline_lines(inc_lines, chain | {abs_inc}))
            except (OSError, IOError) as e:
                # If include file can't be read, keep the original line
                resolved.append({
                    "resolved_path": None,
                    "error": str(e),
                })
                out.append(line)
        return out

    new_lines = _inline_lines(text.split("\n"), set())
    return "\n".join(new_lines), resolved, unresolved


def preprocess_file(filepath: str, include_dirs: Optional[List[str]] = None,
                     fc: str = "gfortran",
                     fixed_format: Optional[bool] = None,
                     defines: Optional[List[str]] = None) -> dict:
    """Preprocess a single Fortran file.

    *fc*: Fortran compiler name.  Controls column-72 padding in fixed-format
    string continuation: gfortran preserves trailing spaces (standard F77),
    ifort strips them only when compiled without ``-fpp`` preprocessing.

    *defines*: the macro operations this unit's BUILD used (``-DNAME``,
    ``-UNAME``), as recorded on the protocol's preprocess edge.  They decide
    which branch's ``#define`` is in force, so a macro table read without them
    can return a definition the build never used.
    """
    if include_dirs is None:
        include_dirs = []
    # The source file's own directory is part of the include search path:
    # compilers resolve INCLUDE / '#include "..."' there implicitly, and
    # CMake Fortran targets put CMAKE_CURRENT_SOURCE_DIR on -I, so an
    # angle-bracket '#include <GEN.inc>' of a sibling generated .inc
    # resolves too.  Without it the directive passes through into the
    # generated C++ and g++ compiles the Fortran-syntax .inc (MYSTRAN
    # PRINT_BUILD_INFO BUILD_FAIL).
    source_dir = os.path.dirname(os.path.abspath(filepath))
    if source_dir not in include_dirs:
        include_dirs = [source_dir] + include_dirs

    with open(filepath, "r", encoding="utf-8", errors="surrogateescape") as f:
        raw_text = f.read()

    fpp = _detect_fpp(raw_text)

    # 1. Normalize line endings
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    # 2. For fixed-format files, join continuation lines into logical lines
    #    (so string literals spanning multiple continuation lines are complete)
    is_fixed = (_is_fixed_format(filepath) if fixed_format is None
                else fixed_format)
    if is_fixed:
        joined = _join_fixed_format(lines, fc=fc, fpp=fpp)
        text = "".join(joined)

    # 3. Resolve INCLUDE directives (inline included files)
    text, included_files, unresolved_includes = _inline_includes(
        text, filepath, include_dirs)

    # 3b. C preprocessor CONDITIONAL directives are carried VERBATIM into
    # the generated C++ and the C++ compiler performs the branch cut.  That
    # is the contract: alforce does not evaluate the conditions itself.
    #
    # There used to be an evaluator here that dropped a group whose
    # condition was decidable over an EMPTY macro set (``#ifdef X`` ->
    # false, ``#ifndef X`` -> true, ``defined(X)`` -> false).  It was added
    # because passing a guard through alone broke ``iparam2stage.F`` — but
    # the cause was NOT passthrough: dropping the guard's ``#endif`` is
    # (see the note on the removed evaluator in git history).  Evaluating
    # conditions also silently deletes the branch, so a caller that defines
    # the macro gets the other branch's value: for
    # ``#ifdef F2C_TEST_MACRO / v = 42 / #else / v = 7 / #endif`` with the
    # macro defined, gfortran prints 42 and the converted code printed 7.
    # Both defects are gone: the guards are emitted whole, and the lexer no
    # longer reads a directive's column 6 as a continuation marker
    # (``_next_is_fixed_continuation``).

    # 3c. FUNCTION-LIKE and OBJECT-LIKE MACROS are expanded to the definition
    # the BUILD's compiler had in force.  This is Fortran-side semantics that
    # nothing downstream can repair: ``generic,public :: get =>
    # MAYBEWRAP(json_file_get_object)`` is not valid Fortran until the macro
    # is expanded (016), so a parser that receives the name unexpanded loses
    # the whole generic binding — and the C++ compiler cannot cover for it,
    # because the text it would have to preprocess is Fortran.
    #
    # CONDITIONAL directives (``#if``/``#ifdef``/``#else``/``#endif``) are
    # NOT evaluated and NOT consumed here: every branch is kept, and the
    # C++ compiler performs the branch cut on the emitted text — if a branch
    # is live and a name in it does not exist, that compiler reports it.  The
    # macro table is read from the compiler (``-E -dM``) rather than by
    # evaluating conditions here, which is what lets the two coexist: the
    # table already reflects the branch the build took, while the text keeps
    # all of them.
    macro_table: Dict[str, Tuple[Optional[List[str]], str]] = {}
    if "#define" in text:
        declared = _macro_table_from_source(text)
        if declared:
            active = _active_macros(filepath, fc, list(defines or ()),
                                    include_dirs)
            macro_table = {k: v for k, v in active.items() if k in declared}
    if macro_table:
        text = _expand_macros(text, macro_table)

    # 4. Detect encoding (simplified: assume utf-8 or ascii)
    encoding = "ascii"
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        encoding = "utf-8"

    # 5. Record includes (from the final resolved text, after inlining).
    includes = _collect_include_names(text)

    # 5b. Which lines THIS FILE'S BUILD compiles (author's ruling: a
    # conditional group is a scope — one branch ∪ the text outside it, the
    # branches never visible to each other).  The emitted C++ keeps every
    # branch verbatim and the C++ compiler cuts it; the ANALYSIS must be told
    # the answer, or a per-name fold reads a branch this build does not
    # compile and answers for a program that is not being built — measured:
    # ``json_kinds.F90`` declares ``IK`` in every branch, the build's own
    # branch says ``int32``, and the FIRST branch's ``int8`` (1 byte) won, so
    # a generic specific's dummy was typed against a mismatch and the unit
    # produced no .cpp (H008).  ``None`` = cannot answer → every branch is
    # analysed, exactly as before (see src/hir/branch_scope.py).
    compiled_lines = branch_scope.compiled_lines(
        text, filepath, defines=list(defines or ()),
        include_dirs=include_dirs, is_fixed=is_fixed)
    compiled = None if compiled_lines is None else sorted(compiled_lines)

    # 6. Generate line map (output line → source info).
    line_map = _build_line_map(text, filepath)

    return {
        "preprocessed_text": text,
        "includes": includes,
        "line_map": line_map,
        "encoding": encoding,
        "included_files": included_files,
        "unresolved_includes": unresolved_includes,
        # The build's own branch scope, as source line numbers of
        # ``preprocessed_text`` (empty = no conditional compilation).
        "compiled_lines": compiled,
        "warnings": [],
        "format": "fixed" if is_fixed else "free",
        # An unresolvable cpp #include is a conversion error: the original
        # Fortran build's -I resolves it, so alforce is missing an include
        # dir.  Mark the file so downstream marks it F2C_FAIL instead of
        # silently emitting a .cpp that calls undefined symbols.
        "status": "error" if unresolved_includes else "ok",
    }


def _detect_fpp(raw_text: str) -> bool:
    """Detect whether ifort -fpp preprocessing applies.

    ifort's -fpp rewrites the column-72 filler of a continued character
    context as a ``$`` marker that participates in the literal/Hollerith
    value.  Files compiled WITHOUT preprocessing (Fortran_PREPROCESS OFF,
    declared via the NEEDS_NO_PREPROCESS marker in a comment line) follow
    ifort's native behaviour instead: the filler is ignored.  gfortran
    always preserves the filler, so fpp only matters for ifort.
    """
    for line in raw_text.split("\n"):
        if line[:1] in 'Cc*!' and 'NEEDS_NO_PREPROCESS' in line:
            return False
    return True


def _collect_include_names(text: str) -> List[str]:
    """Collect INCLUDE names from the resolved text (after inlining)."""
    includes = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.upper().startswith("INCLUDE "):
            parts = stripped.split("'")
            if len(parts) >= 3:
                includes.append(parts[1])
    return includes


def _build_line_map(text: str, filepath: str) -> List[Dict[str, Any]]:
    """Build the output-line → source-info mapping."""
    line_map = []
    for i in range(1, len(text.split("\n")) + 1):
        line_map.append({
            "output_line": i,
            "source_file": filepath,
            "source_line": i,
        })
    return line_map


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 2: Preprocess Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--include-dir", action="append", default=[],
                        help="Additional directory to search for INCLUDE files (may be repeated)")
    parser.add_argument("--fc", default="gfortran",
                        help="Fortran compiler (gfortran: keep column-72 padding; ifort: strip)")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step2_preproc")

    # Read manifest
    manifest = read_json(args.work_dir, "manifest.json")

    # Process each file
    preproc: Dict[str, Any] = {
        "step": "preproc",
        "files": [],
    }

    for finfo in manifest["files"]:
        filepath = finfo["path"]
        if not os.path.exists(filepath):
            print(f"WARNING: File not found: {filepath}", file=sys.stderr)
            continue

        flags = FileCompileFlags.from_dict(finfo.get("flags", {}))
        include_dirs = list(args.include_dir)
        for d in flags.include_dirs:
            if d not in include_dirs:
                include_dirs.append(d)
        # Per-file compile_commands flags win when present; otherwise the
        # global --fc compiler identity applies (mirrors flags_for_file).
        fc = flags.compiler if finfo.get("flags") else args.fc
        result = preprocess_file(filepath, include_dirs=include_dirs,
                                 fc=fc, fixed_format=flags.fixed_format,
                                 defines=flags.defines)
        result["id"] = finfo["id"]
        result["source_path"] = filepath
        result["flags"] = finfo.get("flags", {})
        preproc["files"].append(result)

    write_json(args.work_dir, "preproc.json", preproc)
    print(f"Preprocessed {len(preproc['files'])} file(s)")


if __name__ == "__main__":
    main()
