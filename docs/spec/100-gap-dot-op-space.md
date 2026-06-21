# gap_dot_op_space: Support space-separated dotted Fortran operators

## Problem

Fortran allows spaces within dotted operators, e.g. `. AND .` is equivalent to `.AND.`.
The Lexer's dotted operator handler did not skip spaces, causing `K. LE .0` to be mis-tokenized.

## Root Cause

`_tokenize_line()` in `src/lexer/lexer.py` — when matching a leading dot (`.`), the operator
recognition loop expected contiguous characters and did not skip internal whitespace.

## Fix

Added a space-skipping branch in the dotted operator handler (`src/lexer/lexer.py`).
When a dot is followed by whitespace, the handler scans forward past whitespace,
then matches against known dotted operators (`.AND.`, `.OR.`, `.EQ.`, `.LE.`, etc.).

## Files Changed

- `src/lexer/lexer.py`: Added whitespace-skipping logic in dotted operator tokenization (~441-487)
