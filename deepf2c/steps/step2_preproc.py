#!/usr/bin/env python3
"""
Step 2: PREPROCESS — Fortran source preprocessing.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from deepf2c.pipeline_utils import read_json, write_json, setup_logging, text_sha256


def _is_fixed_format(filepath: str) -> bool:
    """Determine if a Fortran file uses fixed format based on extension."""
    import os
    ext = os.path.splitext(filepath)[1].lower()
    # .f90, .f95, .f03, .f08, .F90 etc are free format
    return ext not in {'.f90', '.f95', '.f03', '.f08',
                        '.F90', '.F95', '.F03', '.F08'}


def _strip_inline_comment(line: str) -> str:
    """Remove Fortran inline comment (!) content from a line.

    Only removes comments outside string literals.
    """
    in_string = False
    sq = ''
    for ci, ch in enumerate(line):
        if in_string:
            if ch == sq:
                in_string = False
        elif ch in "'\"":
            in_string = True
            sq = ch
        elif ch == '!':
            return line[:ci]
    return line


def _is_inside_string(text: str) -> bool:
    """Check if text ends inside an open string literal.

    Tracks single-quote and double-quote state. Returns True if the
    last quote in ``text`` is an opening quote (i.e., the string is
    still open at the end of the text).
    """
    in_string = False
    sq = ''
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            if ch == sq:
                # Check for escaped quote ('')
                if i + 1 < len(text) and text[i + 1] == sq:
                    i += 2
                    continue
                in_string = False
        elif ch in "'\"":
            in_string = True
            sq = ch
        i += 1
    return in_string


def _join_fixed_format(lines: list[str]) -> list[str]:
    """Join fixed-format Fortran continuation lines.

    Returns logical lines with 6-column padding preserved so the
    fixed-format lexer can still apply column rules.

    Rules applied:
    - Columns 73+ are truncated (fixed-format ignores them)
    - Lines with non-blank, non-zero, non-tab in column 6 are continuations
    - Blank lines (cols 1-72 all spaces) are skipped — they don't break
      the continuation chain
    - Short lines (len < 7) are padded to at least 7 chars so column
      analysis works uniformly
    - Comment lines (C/c/* in column 1) are skipped — they don't participate
    - Inline comments (!) are stripped from each logical line after joining,
      but continuation fragments that join within a string literal are not
      stripped (to avoid treating ! inside a string as an inline comment).
    """
    PAD = ' ' * 6
    # Step 1: truncate to 72 columns and normalize
    processed = []
    for line in lines:
        stripped = line.rstrip('\n\r')
        # fixed-format: cols 73+ are ignored
        if len(stripped) > 72:
            stripped = stripped[:72]
        processed.append(stripped)

    # Step 2: remove trailing empty line
    while processed and processed[-1] == '':
        processed.pop()

    # Step 3: join continuations
    result = []
    for line in processed:
        # Check for comment line: C/c/* in column 1 — they must be detected
        # BEFORE padding, since padding pushes the comment char out of col 1
        is_comment = bool(line) and line[0] in 'Cc*'

        if len(line) < 7:
            line = PAD + line

        # Check if line is blank (cols 1-72 all spaces) — skip it
        if line.rstrip(' ') == '':
            continue

        # Skip comment lines — they don't participate in the continuation chain
        if is_comment:
            continue

        cont_char = line[5]
        if cont_char not in (' ', '0', '\t') and result:
            # Continuation: check if previous logical line is inside a string
            # literal. If so, do NOT strip inline comments from the
            # continuation fragment — ! is part of the string, not a comment.
            inside_string = _is_inside_string(result[-1])
            stmt = line[6:] if len(line) > 6 else ''
            if not inside_string:
                stmt = _strip_inline_comment(stmt)
            result[-1] = result[-1] + stmt
        else:
            # New logical line: strip inline comment to keep code clean
            line = _strip_inline_comment(line)
            result.append(line)

    return [l + '\n' for l in result]


def _join_free_format(lines: list[str]) -> list[str]:
    """Join free-format Fortran continuation lines.

    Free format rules:
    - Line ending with '&' (possibly with trailing whitespace and comment) continues
    - Next line may start with '&' (stripped)
    """
    result = []
    for line in lines:
        stripped = line.rstrip('\n\r')
        # Does this line end with '&'? (continuation marker)
        # Ignore trailing comments (!) when checking for & continuation
        comment_pos = stripped.find('!')
        check_part = stripped[:comment_pos] if comment_pos >= 0 else stripped
        if check_part.rstrip().endswith('&'):
            # Continuation: strip trailing & and append to accumulator
            if comment_pos >= 0:
                # Keep the comment on this line
                cont_part = check_part.rstrip()[:-1]  # remove &
            else:
                cont_part = check_part.rstrip()[:-1]
            if result:
                result[-1] = result[-1].rstrip('\n\r') + cont_part
            else:
                result.append(cont_part + '\n')
        elif result and (stripped.lstrip().startswith('&')):
            # Leading & on continuation line: strip it and append
            leading_stripped = stripped.lstrip()
            cont_part = leading_stripped[1:] if leading_stripped.startswith('&') else stripped
            result[-1] = result[-1].rstrip('\n\r') + cont_part
        else:
            result.append(line)
    return result


def preprocess_file(filepath: str) -> dict:
    """Preprocess a single Fortran file."""
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()

    # 1. Normalize line endings
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    # 2. For fixed-format files, join continuation lines into logical lines
    #    (so string literals spanning multiple continuation lines are complete)
    if _is_fixed_format(filepath):
        joined = _join_fixed_format(lines)
        text = "".join(joined)

    # 3. Detect encoding (simplified: assume utf-8 or ascii)
    encoding = "ascii"
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        encoding = "utf-8"

    # 4. Record includes (simplified: just note INCLUDE lines)
    includes = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.upper().startswith("INCLUDE "):
            parts = stripped.split("'")
            if len(parts) >= 3:
                includes.append(parts[1])

    # 5. Generate line map (output line → source info)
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
        "warnings": [],
    }


def main():
    parser = argparse.ArgumentParser(description="Step 2: Preprocess Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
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

        result = preprocess_file(filepath)
        result["id"] = finfo["id"]
        result["source_path"] = filepath
        preproc["files"].append(result)

    write_json(args.work_dir, "preproc.json", preproc)
    print(f"Preprocessed {len(preproc['files'])} file(s)")


if __name__ == "__main__":
    main()
