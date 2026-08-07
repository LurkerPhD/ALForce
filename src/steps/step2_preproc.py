#!/usr/bin/env python3
"""
Step 2: PREPROCESS — Fortran source preprocessing.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import sys, os

import argparse
from typing import List, Optional, Tuple
from src.pipeline_utils import read_json, write_json, setup_logging


_FIXED_FORM_COL_WIDTH = 72  # F77 fixed-format code field width (columns 1-72)


def _is_fixed_format(filepath: str) -> bool:
    """Determine if a Fortran file uses fixed format based on extension and content."""
    import os
    import re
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
        _FORT_C_KEYWORDS = {'CONTAINS', 'CALL', 'COMMON', 'COMPLEX', 'CHARACTER',
                            'CYCLE', 'CLOSE', 'CONTINUE', 'CASE'}
        try:
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                for line in f:
                    stripped = line.rstrip('\n\r')
                    if stripped and stripped[0] in 'Cc*':
                        word = stripped.split()[0].upper() if stripped.split() else ''
                        # Extract only the leading alphabetic stem so that
                        # ``COMPLEX(KIND=8),`` is reduced to ``COMPLEX``.
                        stem = re.match(r'[A-Z_]+', word)
                        keyword = stem.group(0) if stem else word
                        if keyword not in _FORT_C_KEYWORDS:
                            return True
        except OSError:
            pass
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
    """Check if text ends with an unterminated Hollerith constant (nH...).

    A Hollerith constant is ``nH`` followed by exactly ``n`` characters.
    Returns True if the text ends with a Hollerith prefix whose content
    has not yet been fully consumed — i.e., fewer than ``n`` characters
    follow the ``H``.

    *tail_padding*: number of trailing characters in *text* that are
    column-72 filler (spaces).  These are excluded from the Hollerith
    content when checking completeness, so a constant whose remaining
    characters all fall in the filler still counts as unterminated and
    the continuation line provides the missing characters.

    Character literals are skipped (quotes inside them are not Hollerith
    markers), mirroring _is_inside_string which skips Hollerith content.
    """
    import re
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
    out = []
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
            if in_str:
                # Literal tab inside a string value: preserve the character,
                # but still count it toward the column position.
                out.append('\t')
                if fc == "gfortran" and col <= 6:
                    col = 7
                else:
                    col += 1
            elif fc == "gfortran" and col <= 6:
                # Tab in the label/continuation field: the following
                # character starts the statement field at column 7.
                out.append(' ' * (7 - col))
                col = 7
            else:
                out.append(' ')
                col += 1
            i += 1
        elif in_str:
            out.append(ch)
            col += 1
            i += 1
            if ch == str_q:
                if i < n and line[i] == str_q:
                    # Doubled quote: escaped quote inside a literal.
                    out.append(line[i])
                    col += 1
                    i += 1
                else:
                    in_str = False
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


def _join_fixed_format(lines: List[str], fc: str = "gfortran",
                       fpp: bool = True) -> List[str]:
    """Join fixed-format Fortran continuation lines.

    *fc*: Fortran compiler name.  gfortran preserves column-72 trailing spaces
    inside continued string literals (standard F77 behaviour); ifort strips
    them only when compiled without ``-fpp`` preprocessing (see *fpp*).

    *fpp*: whether the source is compiled with the ifort ``-fpp``
    preprocessor.  This only matters for ifort: with ``-fpp`` (the default)
    the preprocessor rewrites the column-72 filler of a continued character
    context as a ``$`` continuation marker that participates in the
    literal/Hollerith value, so the filler must be preserved.  Without
    ``-fpp`` (Fortran_PREPROCESS OFF, e.g. files declared with the
    ``NEEDS_NO_PREPROCESS`` marker), ifort ignores the filler.

    Returns logical lines with 6-column padding preserved so the
    fixed-format lexer can still apply column rules.

    Rules applied:
    - Columns 73+ are truncated (fixed-format ignores them); tabs are expanded
      per the compiler's column rules (see _expand_fixed_form_tabs) before
      truncation so the effective column is used
    - Lines with non-blank, non-zero, non-tab in column 6 are continuations
    - Outside a character literal, a continuation fragment joins DIRECTLY
      after the previous line's last character — no column-72 filler is
      inserted, so an identifier split across the break rejoins (verified
      against gfortran: RDI + US → RDIUS, not "RDI US")
    - Inside an open character literal, each physical line contributes
      columns 7-72 including column-filler spaces (F77 standard)
    - A line that ends inside an open character literal forces the next
      non-blank, non-comment line to be a continuation (F77 char-context
      rule) — blank and comment lines in between are skipped without
      breaking the chain
    - Blank lines (cols 1-72 all spaces) are skipped — they don't break
      the continuation chain
    - Short lines (len < 7) are padded to at least 7 chars so column
      analysis works uniformly
    - Comment lines (C/c/* in column 1) are skipped — they don't participate
    - Inline comments (!) are stripped from each logical line after joining,
      but continuation fragments that join within a string literal are not
      stripped (to avoid treating ! inside a string as an inline comment).
    - A continued character literal spans only columns 7-72 of each physical
      line; columns 73+ (sequence-number field) never become part of the
      literal value.
    """
    # Step 1: normalize, handle $, and apply fixed-form column rules.
    # gfortran and ifort both truncate fixed-form lines at column 72
    # (the F77 punch-card limit).  Tabs are expanded per the compiler's
    # column rules BEFORE truncation so the effective column is used.
    _TRUNCATE_AT = _FIXED_FORM_COL_WIDTH
    processed = []
    for line in lines:
        stripped = line.rstrip('\n\r')
        # Strip VMS $ terminator at end of line (acts as statement separator
        # in VMS fixed-format Fortran). Only strip $ when it appears at the
        # end (possibly trailing whitespace), not inside string literals.
        # When $ is present, skip the fixed-format truncation because
        # VMS systems didn't have the punch-card column limit.
        had_dollar = stripped.rstrip('\n\r').endswith('$')
        stripped = stripped.rstrip('\n\r').rstrip('$')
        # Fixed-format: cols beyond limit are ignored (unless $ was present)
        if had_dollar:
            processed.append(_expand_fixed_form_tabs(stripped, fc))
        else:
            processed.append(_expand_fixed_form_tabs(stripped, fc, truncate_at=_TRUNCATE_AT))

    # Step 2: remove trailing empty line
    while processed and processed[-1] == '':
        processed.pop()

    # Step 3: join continuations
    result = []
    prev_pad = 0  # padding added to the PREVIOUS physical line (72 - orig_len)
    prev_overflow = 0  # chars past col 72 kept from the PREVIOUS physical line
    for line in processed:
        # Check for comment line: C/c/* in column 1 — they must be detected
        # BEFORE padding, since padding pushes the comment char out of col 1.
        # Also handle ! in column 1 (free-format comment convention commonly
        # used even in fixed-format files by modern Fortran compilers).
        is_comment = bool(line) and line[0] in 'Cc*!'

        if len(line) < 7:
            # Short line: pad to at least 7 chars by appending spaces on the right,
            # NOT prepending on the left, which would shift the column-6 continuation
            # marker out of position.
            line = line.ljust(7)

        # If the accumulated logical line still has an open character literal,
        # the character context (not the column-6 marker) is the continuation
        # indicator: the next non-blank, non-comment line keeps the literal
        # going until its closing quote.  Blank and comment lines in between
        # are skipped without breaking the chain.
        prev_in_string = _is_inside_string(result[-1]) if result else False

        # In a character context, columns 73+ belong to the sequence-number
        # field and are ignored, so blank-line detection must look at cols 7-72.
        check_line = line[:_FIXED_FORM_COL_WIDTH] if prev_in_string else line
        if check_line.rstrip(' ') == '':
            continue

        # Skip comment lines — they don't participate in the continuation chain
        if is_comment:
            continue

        # Save original length before padding so we can compute
        # how much filler was added.  This matters for
        # string-literal continuations: ifort does NOT preserve trailing
        # column-filler spaces inside continued character literals, so we
        # must strip them when joining inside a string.
        orig_len = len(line)

        # Character context: the continued literal only spans cols 7-72 of
        # each physical line.  Cols 73+ are ignored (sequence-number field),
        # so truncate before joining.
        if prev_in_string and len(line) > _FIXED_FORM_COL_WIDTH:
            line = line[:_FIXED_FORM_COL_WIDTH]
            cur_overflow = 0  # already excluded from the content
        else:
            # Cols 73+ of a non-truncated line stay in the joined text and
            # must be trimmed when the next line joins in a character context.
            cur_overflow = max(0, orig_len - _FIXED_FORM_COL_WIDTH)

        # Fixed-format column-72 filler.  Filler spaces belong to the
        # logical line ONLY inside a character literal, where each physical
        # line contributes columns 7-72 (standard F77; gfortran preserves
        # the filler, ifort strips it below).  Outside a character context
        # a continuation fragment appends DIRECTLY after the previous line's
        # last character — inserting filler there would split an identifier
        # across the break (e.g. "RDI" at the end of a line + "US" on the
        # continuation line must rejoin as "RDIUS", matching gfortran, not
        # "RDI US").
        in_string_now = _is_inside_string(line)
        # A line that ends inside an open Hollerith constant (nH... with
        # fewer than n characters following) is also a character context:
        # fixed-form columns 7-72 of each physical line belong to the
        # Hollerith value (F77 standard), so the column-72 filler must be
        # preserved across the break (e.g. "18HNUMBER" ending at column 71
        # + the col-72 space + continued "OF STATIONS" = "NUMBER OF
        # STATIONS", verified against gfortran and ifort).
        inside_hollerith_now = _is_inside_hollerith(line)
        fill = prev_in_string or in_string_now or inside_hollerith_now
        if fill and len(line) < _FIXED_FORM_COL_WIDTH:
            line = line + ' ' * (_FIXED_FORM_COL_WIDTH - len(line))
        cur_pad = max(0, _FIXED_FORM_COL_WIDTH - orig_len) if fill else 0

        cont_char = line[5]
        if (cont_char not in (' ', '0', '\t') or prev_in_string) and result:
            # Continuation: check if previous logical line is inside a string
            # literal or a Hollerith constant.  In either case, do NOT strip
            # inline comments (!), and strip column-72 filler (ifort does not
            # preserve trailing filler spaces inside character contexts).
            inside_string = _is_inside_string(result[-1])
            inside_hollerith = _is_inside_hollerith(result[-1], prev_pad)
            stmt = line[6:]
            if not inside_string and not inside_hollerith:
                stmt = _strip_inline_comment(stmt)
            else:
                # Character context: cols 73+ (sequence area) of the previous
                # physical line are never part of the literal value.
                if prev_overflow > 0:
                    result[-1] = result[-1][:-prev_overflow]
                # Column-72 filler handling:
                # - gfortran: preserve filler (standard F77 column padding)
                # - ifort, continued STRING literal: strip filler — ifort
                #   does not preserve the column-72 filler of a continued
                #   character literal even with -fpp preprocessing
                #   (verified against ifort reference output, e.g.
                #   gap_fmt_cont_char "LOSS" + continued "DIFFUSION" =
                #   "LOSSDIFFUSION", no filler spaces).
                # - ifort, continued Hollerith with -fpp (default):
                #   preserve filler — the preprocessor turns it into a '$'
                #   continuation marker that participates in the Hollerith
                #   value (verified against ifort reference output, e.g.
                #   "18HNUMBER" ending at col 71 + col-72 filler +
                #   "OF STATIONS" = "NUMBER OF STATIONS").
                # - ifort, continued Hollerith without -fpp
                #   (Fortran_PREPROCESS OFF, declared via the
                #   NEEDS_NO_PREPROCESS marker): strip filler — ifort
                #   ignores the column-72 filler of a continued character
                #   context (verified against ifort reference output, e.g.
                #   "17hLMnO" + continued "PqRstUvWxyZ@#" =
                #   "LMnOPqRstUvWxyZ@#" with no filler spaces).
                if fc != "gfortran" and (not fpp or inside_string):
                    if prev_pad > 0:
                        result[-1] = result[-1][:-prev_pad]
                    if cur_pad > 0:
                        stmt = stmt[:-cur_pad]
                        cur_pad = 0
            result[-1] = result[-1] + stmt
        else:
            # New logical line: strip inline comment to keep code clean
            line = _strip_inline_comment(line)
            result.append(line)
            prev_pad = 0  # reset for new logical line
            prev_overflow = 0

        prev_pad = cur_pad
        prev_overflow = cur_overflow

    result = [l.rstrip(chr(36)) for l in result]
    return [l + '\n' for l in result]




def _resolve_include_line(line: str, source_dir: str, include_dirs: List[str]) -> Optional[str]:
    """Resolve an INCLUDE line to the full path of the included file.

    Returns the resolved path as a string, or None if not found.
    """
    stripped = line.strip()
    if not stripped.upper().startswith("INCLUDE "):
        return None

    # Extract quoted filename (handle both single and double quotes)
    for q in ("'", '"'):
        if q in stripped:
            parts = stripped.split(q)
            if len(parts) >= 3:
                fname = parts[1]
                break
    else:
        return None

    # Search order: source dir first, then include dirs
    candidates = [os.path.join(source_dir, fname)]
    for d in include_dirs:
        candidates.append(os.path.join(d, fname))

    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def _inline_includes(text: str, filepath: str, include_dirs: List[str]) -> Tuple[str, List[dict]]:
    """Resolve and inline INCLUDE directives in preprocessed text.

    Returns (new_text, included_file_infos) where included_file_infos is a
    list of dicts with keys: included_path, resolved_path.
    """
    source_dir = os.path.dirname(os.path.abspath(filepath))
    resolved = []
    lines = text.split("\n")
    new_lines = []

    for line in lines:
        inc_path = _resolve_include_line(line, source_dir, include_dirs)
        if inc_path:
            try:
                with open(inc_path, "r", encoding="utf-8", errors="replace") as f:
                    inc_text = f.read()
                # Normalize line endings
                inc_text = inc_text.replace("\r\n", "\n").replace("\r", "\n")
                resolved.append({
                    "resolved_path": inc_path,
                    "content": inc_text,
                })
                # Insert included content, preserving empty line count
                inc_lines = inc_text.split("\n")
                # Strip trailing empty line from inc_lines (the file may or may not
                # end with a newline — the split produces a trailing '' for files
                # that end with '\n')
                if inc_lines and inc_lines[-1] == '':
                    inc_lines = inc_lines[:-1]
                new_lines.extend(inc_lines)
            except (OSError, IOError) as e:
                # If include file can't be read, keep the original line
                resolved.append({
                    "resolved_path": None,
                    "error": str(e),
                })
                new_lines.append(line)
        else:
            new_lines.append(line)

    return "\n".join(new_lines), resolved


def preprocess_file(filepath: str, include_dirs: Optional[List[str]] = None,
                     fc: str = "gfortran") -> dict:
    """Preprocess a single Fortran file.
    
    *fc*: Fortran compiler name.  Controls column-72 padding in fixed-format
    string continuation: gfortran preserves trailing spaces (standard F77),
    ifort strips them only when compiled without ``-fpp`` preprocessing.
    """
    if include_dirs is None:
        include_dirs = []

    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()

    # ifort's -fpp preprocessing changes the semantics of a continued
    # character context: it rewrites the column-72 filler as a '$'
    # continuation marker that participates in the literal/Hollerith value.
    # Files compiled WITHOUT preprocessing (Fortran_PREPROCESS OFF, declared
    # in the source via the NEEDS_NO_PREPROCESS marker) follow ifort's
    # native behaviour instead: the filler is ignored.  Detect the marker so
    # the fixed-form join mirrors the real build configuration.  The marker
    # is only recognized in comment lines (column-1 C/c/*/!), matching the
    # CMake-side Fortran_PREPROCESS OFF detection.  gfortran always
    # preserves the filler (standard F77), so fpp only matters for ifort.
    fpp = True
    for line in raw_text.split("\n"):
        if line[:1] in 'Cc*!' and 'NEEDS_NO_PREPROCESS' in line:
            fpp = False
            break

    # 1. Normalize line endings
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    # 2. For fixed-format files, join continuation lines into logical lines
    #    (so string literals spanning multiple continuation lines are complete)
    if _is_fixed_format(filepath):
        joined = _join_fixed_format(lines, fc=fc, fpp=fpp)
        text = "".join(joined)

    # 3. Resolve INCLUDE directives (inline included files)
    text, included_files = _inline_includes(text, filepath, include_dirs)

    # 4. Detect encoding (simplified: assume utf-8 or ascii)
    encoding = "ascii"
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        encoding = "utf-8"

    # 5. Record includes (from the final resolved text, after inlining)
    includes = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.upper().startswith("INCLUDE "):
            parts = stripped.split("'")
            if len(parts) >= 3:
                includes.append(parts[1])

    # 6. Generate line map (output line → source info)
    line_map = []
    for i, line in enumerate(text.split("\n"), 1):
        line_map.append({
            "output_line": i,
            "source_file": filepath,
            "source_line": i,
        })

    return {
        "preprocessed_text": text,
        "includes": includes,
        "line_map": line_map,
        "encoding": encoding,
        "included_files": included_files,
        "warnings": [],
        "format": "fixed" if _is_fixed_format(filepath) else "free",
    }


def main():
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
    preproc = {
        "step": "preproc",
        "files": [],
    }

    for finfo in manifest["files"]:
        filepath = finfo["path"]
        if not os.path.exists(filepath):
            print(f"WARNING: File not found: {filepath}", file=sys.stderr)
            continue

        result = preprocess_file(filepath, include_dirs=args.include_dir, fc=args.fc)
        result["id"] = finfo["id"]
        result["source_path"] = filepath
        preproc["files"].append(result)

    write_json(args.work_dir, "preproc.json", preproc)
    print(f"Preprocessed {len(preproc['files'])} file(s)")


if __name__ == "__main__":
    main()
