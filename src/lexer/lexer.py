"""
Fortran lexical analyzer (tokenizer).

Handles both:
- Fixed format (F77): columns 1-72 code, 73+ ignored, column 6 continuation
- Free format (F90): & continuation, ! comments, no column restrictions

Tokens produced:
    KEYWORD, IDENTIFIER, INTEGER, REAL, DOUBLE, COMPLEX,
    STRING, OPERATOR, DELIMITER, LABEL, COMMENT, EOL, EOF
"""

import re
from enum import Enum, auto
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


class TokenKind(Enum):
    KEYWORD = auto()
    IDENTIFIER = auto()
    INTEGER_LIT = auto()
    REAL_LIT = auto()
    DOUBLE_LIT = auto()
    COMPLEX_LIT = auto()
    STRING_LIT = auto()
    HOLLERITH = auto()
    HEX_LIT = auto()
    OCTAL_LIT = auto()
    BINARY_LIT = auto()
    OPERATOR = auto()
    DELIMITER = auto()
    LABEL = auto()
    EOL = auto()
    EOF = auto()


@dataclass
class Token:
    kind: TokenKind
    value: str
    line: int = 0
    col: int = 0
    source_file: str = ""

    def __repr__(self):
        return f"Token({self.kind.name}, '{self.value}', line={self.line}, col={self.col})"


# ── Fortran keywords ───────────────────────────────────────────────

FORTRAN_KEYWORDS = {
    # Program units
    "PROGRAM", "SUBROUTINE",
    "PROCEDURE", "FUNCTION", "BLOCK", "DATA", "END",
    "MODULE", "USE", "CONTAINS", "INTERFACE", "RECURSIVE",
    # Types
    "INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL",
    "CHARACTER", "DOUBLECOMPLEX", "DOUBLEPRECISION", "TYPE", "SEQUENCE", "KIND", "LEN",
    "BYTE",
    # Declarations
    "DIMENSION", "PARAMETER", "IMPLICIT", "NONE", "EXTERNAL",
    "INTRINSIC", "SAVE", "COMMON", "EQUIVALENCE", "DATA", "ENTRY",
    "POINTER", "TARGET", "ALLOCATABLE", "OPTIONAL", "INTENT",
    "PUBLIC", "PRIVATE", "VOLATILE", "NAMELIST", "STRUCTURE", "RECORD",
    # Control flow
    "IF", "THEN", "ELSE", "ELSEIF", "ELSE", "ENDIF",
    "DO", "WHILE", "ENDDO", "CONTINUE", "CYCLE", "EXIT",
    "GOTO", "GO", "TO", "ASSIGN", "PAUSE",
    "SELECT", "DEFAULT", "ENDSELECT",
    "WHERE", "ELSEWHERE", "ENDWHERE",
    "FORALL", "ENDFORALL",
    "RETURN", "STOP", "CALL",
    # I/O
    "READ", "WRITE", "PRINT", "OPEN", "CLOSE", "REWIND",
    "BACKSPACE", "ENDFILE", "INQUIRE", "FORMAT",
    # Attributes / specifiers
    "IN", "OUT", "INOUT", "ONLY", "OPERATOR", "ASSIGNMENT",
    "RESULT", "PURE", "ELEMENTAL", "STAT", "ALLOCATE", "DEALLOCATE",
    "NULLIFY", "ASSOCIATED", "PRESENT",
    # I/O specifiers
    "UNIT", "FMT", "REC", "END", "ERR", "IOSTAT", "FILE",
    "STATUS", "ACCESS", "FORM", "RECL", "BLANK", "POSITION",
    "ACTION", "DELIM", "PAD", "ADVANCE", "NML", "NEXTREC",
    "EOR", "ROUND", "IOMSG",
    # Logical
    "TRUE", "FALSE",
    # Operators written as keywords
    "EQ", "NE", "LT", "LE", "GT", "GE", "NOT", "AND", "OR",
    "EQV", "NEQV",
    # Namelist
    "NAMELIST",
}

# Keywords that can also appear as identifiers in some contexts
SOFT_KEYWORDS = {
    "IN", "OUT", "INOUT", "STAT", "END", "ERR", "UNIT", "FMT",
    "REC", "FILE", "STATUS", "ACCESS", "FORM", "RECL", "BLANK",
    "POSITION", "ACTION", "DELIM", "PAD", "ADVANCE", "NML",
    "CASE",
}


class FortranLexer:
    """Lexer for Fortran 77/90 source code."""

    def __init__(self, source: str, source_file: str = "", free_format: bool = False):
        self.source = source
        self.source_file = source_file
        self.free_format = free_format
        self.pos = 0
        self.line = 1
        self.col = 1
        self.tokens: List[Token] = []
        self._continuation = False

    def tokenize(self) -> List[Token]:
        """Tokenize the entire source and return token list."""
        self.tokens = []
        self.pos = 0
        self.line = 1

        if self.free_format:
            self._tokenize_free_format()
        else:
            self._tokenize_fixed_format()

        self.tokens.append(Token(TokenKind.EOF, "", self.line, self.col, self.source_file))
        return self.tokens

    # ── Fixed format tokenization ──────────────────────────────

    def _tokenize_fixed_format(self):
        """Tokenize F77 fixed-format source."""
        lines = self.source.split("\n")
        n = len(lines)

        for idx, raw_line in enumerate(lines):
            self.col = 1

            # Skip empty lines
            if not raw_line.strip():
                self.line += 1
                continue

            line = raw_line

            # Check for comment line: C, c, * in column 1
            # In F77 fixed format, C/c/* in column 1 ALWAYS indicates a comment line.
            if len(line) >= 1 and line[0] in "Cc*":
                self.line += 1
                continue

            # Handle inline comments: ! (but NOT inside strings or Hollerith constants)
            comment_pos = -1
            in_string = False
            sq = ""
            ci = 0
            while ci < len(line):
                ch = line[ci]
                if in_string:
                    if ch == sq:
                        if ci + 1 < len(line) and line[ci + 1] == sq:
                            # doubled quote → skip
                            ci += 2
                            continue
                        in_string = False
                    ci += 1
                elif ch in "'\"":
                    in_string = True
                    sq = ch
                    ci += 1
                elif ch == "!":
                    comment_pos = ci
                    break
                elif ch.isdigit():
                    # Check for Hollerith constant: <digits>H<chars>
                    digit_start = ci
                    while ci < len(line) and line[ci].isdigit():
                        ci += 1
                    count_str = line[digit_start:ci]
                    # Fixed-form Fortran treats blanks as insignificant between
                    # the digit count and the H descriptor, so "4 HRCOV" is the
                    # same Hollerith constant as "4HRCOV".  But do not treat
                    # "CHARACTER*3 hols" as a Hollerith: the digit follows a
                    # '*' (a kind/length suffix), so the token after it is a
                    # variable name, not Hollerith content.
                    if digit_start > 0 and line[digit_start - 1] == '*':
                        # Not a Hollerith: keep ci past the digits (the '*' was
                        # consumed as an operator; the digits are a length/kind
                        # suffix).  No blank-skip, no H lookup.
                        pass
                    else:
                        while ci < len(line) and line[ci] in ' \t':
                            ci += 1
                    if ci < len(line) and line[ci].upper() == "H":
                        count = int(count_str) if count_str.isdigit() else 0
                        ci += 1  # skip 'H'
                        # Skip the Hollerith content without looking for !
                        end = ci + count
                        while ci < end and ci < len(line):
                            ci += 1
                    # else: not a Hollerith, continue scanning
                else:
                    ci += 1
            if comment_pos >= 0:
                line = line[:comment_pos]

            # Tabs were already expanded (per compiler rules) and the line was
            # truncated at column 72 by the fixed-format preprocessor
            # (step2_preproc._join_fixed_format).  The only tabs that can
            # survive here are literal tab characters inside string literals,
            # which the tokenizer preserves.

            # Check for continuation: non-blank in column 6
            continuation = False
            if len(line) >= 6 and line[5] not in " 0\t":
                continuation = True

            # Get statement label: cols 1-5
            label_str = line[:5].strip()
            if label_str.isdigit():
                self.tokens.append(Token(TokenKind.LABEL, label_str, self.line, 1, self.source_file))

            # Get statement text: cols 7+
            # Note: no column-72 trim here — the preprocessor has already joined
            # continuation lines, so logical lines may exceed 72 characters.
            if len(line) >= 7:
                stmt_text = line[6:]
            else:
                stmt_text = ""

            if stmt_text:
                self._tokenize_line(stmt_text, start_col=7)

                # Check if the NEXT non-comment line is a continuation
                next_is_cont = False
                scan_idx = idx + 1
                while scan_idx < n:
                    scan_line = lines[scan_idx]
                    if scan_line and scan_line[0] in "Cc*!":
                        # Comment line — skip, continue scanning for continuation
                        scan_idx += 1
                        continue
                    # Non-comment line: check for continuation marker at column 6
                    if len(scan_line) >= 6 and scan_line[5] not in " 0\t":
                        next_is_cont = True
                    break

                # Emit EOL at the end of a logical statement, including the
                # final physical continuation line.
                if not next_is_cont:
                    self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 72, self.source_file))

            self.line += 1

    # ── Free format tokenization ───────────────────────────────

    def _tokenize_free_format(self):
        """Tokenize F90 free-format source."""
        lines = self.source.split("\n")
        buffer = ""

        for raw_line in lines:
            self.col = 1

            # Handle & continuation: if line ends with &, continue to next
            stripped = raw_line.strip()

            # Skip empty lines
            if not stripped:
                if buffer:
                    self._tokenize_line(buffer)
                    self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 1, self.source_file))
                    buffer = ""
                self.line += 1
                continue

            # Handle comments
            if stripped.startswith("!"):
                self.line += 1
                continue

            # Remove inline comments (but not inside strings)
            cleaned = self._remove_inline_comments(stripped)

            # Check for trailing &
            if cleaned.endswith("&"):
                buffer += cleaned[:-1]
                self.line += 1
                continue

            # Check for leading & (continuation of previous line)
            if stripped.startswith("&"):
                buffer += cleaned[1:]
                self._tokenize_line(buffer)
                self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 1, self.source_file))
                buffer = ""
                self.line += 1
                continue

            buffer += cleaned
            self._tokenize_line(buffer)
            self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 1, self.source_file))
            buffer = ""
            self.line += 1

        if buffer:
            self._tokenize_line(buffer)
            self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 1, self.source_file))

    def _remove_inline_comments(self, line: str) -> str:
        """Remove inline ! comments, being careful of strings."""
        result = []
        in_string = False
        string_char = ""
        i = 0
        while i < len(line):
            c = line[i]
            if in_string:
                if c == string_char:
                    # Check for doubled quote
                    if i + 1 < len(line) and line[i + 1] == string_char:
                        result.append(c)
                        result.append(c)
                        i += 2
                        continue
                    in_string = False
                result.append(c)
            elif c in "'\"":
                in_string = True
                string_char = c
                result.append(c)
            elif c == "!":
                break
            else:
                result.append(c)
            i += 1
        return "".join(result).rstrip()

    # ── Line-level tokenizer ───────────────────────────────────

    def _tokenize_line(self, text: str, start_col: int = 1):
        """Tokenize a single line of Fortran code."""
        text = text.lstrip()
        if not text:
            return

        i = 0
        line = self.line
        base_col = start_col

        while i < len(text):
            c = text[i]
            col = base_col + i

            # Skip whitespace
            if c.isspace():
                i += 1
                continue

            # String literals
            if c in "'\"":
                quote = c
                j = i + 1
                while j < len(text):
                    if text[j] == quote:
                        if j + 1 < len(text) and text[j + 1] == quote:
                            j += 2  # escaped quote
                            continue
                        break
                    j += 1
                str_val = text[i:j + 1]
                # Check for '...'x / '...'X suffix hex form
                j2 = j + 1
                while j2 < len(text) and text[j2].isspace():
                    j2 += 1
                if j2 < len(text) and text[j2].upper() == "X":
                    hex_val = str_val + text[j2]
                    self.tokens.append(Token(TokenKind.HEX_LIT, hex_val, line, col, self.source_file))
                    i = j2 + 1
                    continue
                self.tokens.append(Token(TokenKind.STRING_LIT, str_val, line, col, self.source_file))
                i = j + 1
                continue

            # Hollerith constants: <count>H<chars>
            if c.isdigit():
                j = i
                while j < len(text) and text[j].isdigit():
                    j += 1
                # Fixed-form Fortran treats blanks as insignificant between the
                # digit count and the H descriptor ("4 HRCOV" == "4HRCOV").
                # But do not treat "CHARACTER*3 hols" as Hollerith: the digit
                # follows a '*' (kind/length suffix), so what follows is a
                # variable name, not Hollerith content.
                if i > 0 and text[i - 1] == '*':
                    k = j
                else:
                    k = j
                    while k < len(text) and text[k] in ' \t':
                        k += 1
                if k < len(text) and text[k].upper() == "H":
                    count = int(text[i:j])
                    h_start = k + 1
                    h_end = h_start + count
                    if h_end <= len(text):
                        content = text[h_start:h_end]
                    else:
                        # Hollerith runs past end-of-line: fewer than <count>
                        # characters remain on the line.  gfortran/ifort accept
                        # this and pad the missing characters with spaces
                        # (e.g. "IDAT(1) = 4HRUN" at EOL → "4HRUN ").
                        content = text[h_start:] + " " * (count - len(text[h_start:]))
                    # Token value is the canonical "nH..." form — the blanks
                    # between the count and H are insignificant and are dropped
                    # so downstream hollerith_chars("nH...") parsing stays valid.
                    h_val = text[i:j] + "H" + content
                    self.tokens.append(Token(TokenKind.HOLLERITH, h_val, line, col, self.source_file))
                    i = h_end
                    continue

            # Hexadecimal: Z'xxx' or X'xxx'
            if c.upper() in ("Z", "X") and i + 1 < len(text) and text[i + 1] in "'\"":
                quote = text[i + 1]
                j = i + 2
                while j < len(text) and text[j] != quote:
                    j += 1
                if j < len(text):
                    hex_val = text[i:j + 1]
                    self.tokens.append(Token(TokenKind.HEX_LIT, hex_val, line, col, self.source_file))
                    i = j + 1
                    continue

            # Octal: O'77' or O"77"
            if c.upper() == "O" and i + 1 < len(text) and text[i + 1] in "'\"":
                quote = text[i + 1]
                j = i + 2
                while j < len(text) and text[j] != quote:
                    j += 1
                if j < len(text):
                    oct_val = text[i:j + 1]
                    self.tokens.append(Token(TokenKind.OCTAL_LIT, oct_val, line, col, self.source_file))
                    i = j + 1
                    continue

            # Binary: B'101' or B"101"
            if c.upper() == "B" and i + 1 < len(text) and text[i + 1] in "'\"":
                quote = text[i + 1]
                j = i + 2
                while j < len(text) and text[j] != quote:
                    j += 1
                if j < len(text):
                    bin_val = text[i:j + 1]
                    self.tokens.append(Token(TokenKind.BINARY_LIT, bin_val, line, col, self.source_file))
                    i = j + 1
                    continue

            # Numbers (integer, real, double)
            if c.isdigit() or (c == "." and i + 1 < len(text) and text[i + 1].isdigit()):
                tok, end_pos = self._lex_number(text, i, line, col)
                self.tokens.append(tok)
                i = end_pos
                continue

            # Identifiers and keywords
            if c.isalpha() or c == "_":
                j = i
                while j < len(text) and (text[j].isalnum() or text[j] == "_"):
                    j += 1
                word = text[i:j]
                upper = word.upper()

                # Check for .KEYWORD. operators
                if upper in ("EQ", "NE", "LT", "LE", "GT", "GE", "NOT", "AND", "OR", "EQV", "NEQV"):
                    # These can be both dotted operators and keywords
                    # Check context: if preceded by . it's an operator
                    pass

                if upper in FORTRAN_KEYWORDS:
                    self.tokens.append(Token(TokenKind.KEYWORD, upper, line, col, self.source_file))
                    i = j
                    continue

                # If the full word is not a keyword, extend it across internal
                # spaces — but ONLY when the next segment is a keyword or a
                # digit suffix (which Fortran treats as part of the same name,
                # e.g. "GOTO 10" → GOTO10, "END IF" → ENDIF, "DIMENSION I" →
                # DIMENSIONI is NOT correct — it's DIMENSION + I).
                # Two bare IDENTIFIERs separated by whitespace are always
                # separate tokens (e.g. "real*8 uvect0 sfdamvect1,psfdamvect1").
                # Track initial word to detect soft-keyword + keyword merges
                # that produce invalid compounds (e.g. "case default" →
                # "casedefault" is not a valid keyword).
                _initial_j = j
                while True:
                    k = j
                    while k < len(text) and text[k] in ' \t':
                        k += 1
                    if k >= len(text):
                        break
                    if text[k].isalnum() or text[k] == "_":
                        j2 = k
                        while j2 < len(text) and (text[j2].isalnum() or text[j2] == "_"):
                            j2 += 1
                        next_word = text[k:j2]
                        # Only merge if the next segment is a keyword or all
                        # digits (Fortran suffix like "CNT1" from "CNT 1").
                        # Two bare identifiers are separate variables.
                        if next_word.upper() in FORTRAN_KEYWORDS or next_word.isdigit():
                            j = j2
                        else:
                            break
                    else:
                        break
                word = text[i:j]
                # Strip internal spaces from identifiers (Fortran ignores them).
                upper = word.upper().replace(' ', '')
                word = word.replace(' ', '')
                upper = word.upper()
                # Roll back merge if a soft keyword was extended with a hard
                # keyword but the result is not itself a known keyword.
                # e.g. "case default" → "casedefault" is invalid.
                if upper not in FORTRAN_KEYWORDS and _initial_j > i:
                    _initial_word = text[i:_initial_j].upper()
                    if _initial_word in SOFT_KEYWORDS:
                        j = _initial_j
                        word = text[i:j]
                        upper = word.upper()

                # Check for .KEYWORD. operators
                if upper in ("EQ", "NE", "LT", "LE", "GT", "GE", "NOT", "AND", "OR", "EQV", "NEQV"):
                    # These can be both dotted operators and keywords
                    # Check context: if preceded by . it's an operator
                    pass

                if upper in FORTRAN_KEYWORDS:
                    self.tokens.append(Token(TokenKind.KEYWORD, upper, line, col, self.source_file))
                    i = j
                    continue

                # If the full word is not a keyword, check if a keyword prefix
                # followed by an identifier should be split (common when fixed-format
                # continuation lines join without a space, e.g. 'dimensionnums(2)').
                split_pos = self._find_keyword_split(upper)
                if split_pos:
                    kw_part = upper[:split_pos]
                    id_part = word[split_pos:]
                    self.tokens.append(Token(TokenKind.KEYWORD, kw_part, line, col, self.source_file))
                    # When DO is split from a number (e.g. DO150I → DO + 150I),
                    # the suffix has a label number followed by the loop variable.
                    # Extract only the digit prefix as the label; reprocess the
                    # remaining identifier part so it gets properly re-lexed.
                    if id_part and id_part[0].isdigit():
                        # Find where digits end
                        k = 0
                        while k < len(id_part) and id_part[k].isdigit():
                            k += 1
                        label_part = id_part[:k]
                        rest_part = id_part[k:]
                        self.tokens.append(Token(TokenKind.INTEGER_LIT, label_part, line, col + split_pos, self.source_file))
                        # Reposition i so the rest gets re-lexed as identifier
                        if rest_part:
                            i = j - len(rest_part)
                            continue
                    else:
                        self.tokens.append(Token(TokenKind.IDENTIFIER, id_part, line, col + split_pos, self.source_file))
                    i = j
                    continue

                self.tokens.append(Token(TokenKind.IDENTIFIER, word, line, col, self.source_file))
                i = j
                continue

            # Dotted operators: .EQ. .NE. .AND. .TRUE. .FALSE. etc.
            # Only recognized dotted operator forms are valid Fortran operators.
            # Also accept forms with optional internal spaces: .AND. ≡ . AND .
            KNOWN_DOTTED_OPS = {
                ".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
                ".NOT.", ".AND.", ".OR.", ".EQV.", ".NEQV.",
                ".TRUE.", ".FALSE.",
            }
            # Map operator names (without dots) to canonical dotted form
            _OP_NAME_TO_DOTTED = {
                "EQ": ".EQ.", "NE": ".NE.", "LT": ".LT.", "LE": ".LE.",
                "GT": ".GT.", "GE": ".GE.",
                "NOT": ".NOT.", "AND": ".AND.", "OR": ".OR.",
                "EQV": ".EQV.", "NEQV": ".NEQV.",
                "TRUE": ".TRUE.", "FALSE": ".FALSE.",
            }
            if c == ".":
                # Try canonical form first: .WORD. (no spaces)
                if i + 1 < len(text) and text[i + 1].isalpha():
                    j = i + 1
                    while j < len(text) and (text[j].isalpha() or text[j] == "_"):
                        j += 1
                    if j < len(text) and text[j] == ".":
                        candidate = text[i:j + 1].upper()
                        if candidate in KNOWN_DOTTED_OPS:
                            self.tokens.append(Token(TokenKind.OPERATOR, candidate, line, col, self.source_file))
                            i = j + 1
                            continue
                # Try space-separated form: . WORD . (with internal spaces)
                _look = i + 1
                while _look < len(text) and text[_look] in (' ', '\t'):
                    _look += 1
                if _look < len(text) and text[_look].isalpha():
                    _word_start = _look
                    while _look < len(text) and (text[_look].isalpha() or text[_look] == '_'):
                        _look += 1
                    _word = text[_word_start:_look].upper()
                    while _look < len(text) and text[_look] in (' ', '\t'):
                        _look += 1
                    if _look < len(text) and text[_look] == '.' and _word in _OP_NAME_TO_DOTTED:
                        self.tokens.append(Token(TokenKind.OPERATOR, _OP_NAME_TO_DOTTED[_word],
                                                  line, col, self.source_file))
                        i = _look + 1
                        continue
                # Otherwise it might be a dot for DEC STRUCTURE member access (pt.x)
                # or a range separator. Emit as a standalone delimiter.
                self.tokens.append(Token(TokenKind.DELIMITER, ".", line, col, self.source_file))
                i += 1
                continue

            # Operators: **, //, ==, /=, <=, >=, <, >

            # Array constructor start: (/
            if c == "(" and i + 1 < len(text) and text[i + 1] == "/":
                self.tokens.append(Token(TokenKind.DELIMITER, "(/", line, col, self.source_file))
                i += 2
                continue

            # Array constructor end: /)
            if c == "/" and i + 1 < len(text) and text[i + 1] == ")":
                self.tokens.append(Token(TokenKind.DELIMITER, "/)", line, col, self.source_file))
                i += 2
                continue


            if c in "+-*/=<>":
                if c == "*" and i + 1 < len(text) and text[i + 1] == "*":  # **
                    self.tokens.append(Token(TokenKind.OPERATOR, "**", line, col, self.source_file))
                    i += 2
                    continue
                if c == "/" and i + 1 < len(text) and text[i + 1] == "/":  # //
                    self.tokens.append(Token(TokenKind.OPERATOR, "//", line, col, self.source_file))
                    i += 2
                    continue
                if c == "/" and i + 1 < len(text) and text[i + 1] == "=":  # /=
                    self.tokens.append(Token(TokenKind.OPERATOR, "/=", line, col, self.source_file))
                    i += 2
                    continue
                if c == "<" and i + 1 < len(text) and text[i + 1] == "=":  # <=
                    self.tokens.append(Token(TokenKind.OPERATOR, "<=", line, col, self.source_file))
                    i += 2
                    continue
                if c == ">" and i + 1 < len(text) and text[i + 1] == "=":  # >=
                    self.tokens.append(Token(TokenKind.OPERATOR, ">=", line, col, self.source_file))
                    i += 2
                    continue
                if c == "=" and i + 1 < len(text) and text[i + 1] == "=":  # ==
                    self.tokens.append(Token(TokenKind.OPERATOR, "==", line, col, self.source_file))
                    i += 2
                    continue
                self.tokens.append(Token(TokenKind.OPERATOR, c, line, col, self.source_file))
                i += 1
                continue

            # Delimiters
            if c in "(),:;%":
                self.tokens.append(Token(TokenKind.DELIMITER, c, line, col, self.source_file))
                i += 1
                continue

            # Unknown
            self.tokens.append(Token(TokenKind.DELIMITER, c, line, col, self.source_file))
            i += 1

    # Short operator keywords that commonly appear as identifier prefixes.
    # These should never trigger a keyword/identifier split because they
    # are Fortran logical/relational operators (EQ, NE, LT, LE, GT, GE,
    # NOT, AND, OR, EQV, NEQV) that cannot start a Fortran statement and
    # frequently appear at the start of longer identifiers (e.g. 'equal',
    # 'anderson', 'origin', 'equiv', 'notify').
    _OPERATOR_KEYWORDS = {"EQ", "NE", "LT", "LE", "GT", "GE",
                          "NOT", "AND", "OR", "EQV", "NEQV"}

    # Fortran keywords that should never participate in continuation-artifact
    # keyword/identifier splitting, because they commonly appear as the prefix
    # of valid Fortran identifiers (e.g. ENTRYS for "entries", or FORMATTER).
    # Splitting them causes false entries in the AST (ENTRYS → ENTRY + S).
    _NON_SPLIT_KEYWORDS = {"ENTRY", "FORMAT", "PRINT", "WRITE", "CLOSE", "CYCLE"}

    @staticmethod
    def _find_keyword_split(upper: str) -> int:
        """Find a split point where a keyword prefix meets an identifier suffix.

        When fixed-format continuation lines join without a space, a keyword
        and identifier can run together (e.g. 'DIMENSIONNUMS(2)').
        This checks if the first part of the word is a known keyword and the
        remainder is a valid identifier start.

        SOFT_KEYWORDS (like IN, OUT, END, CASE) are excluded from splitting
        because they commonly appear as identifier prefixes (e.g. 'inside',
        'output', 'ending', 'casement') rather than separate keywords.

        Only keywords with length >= 4 are considered for splitting.
        Short keywords (IF, DO, TO, GO, OR, IN, etc.) are excluded because
        they commonly appear as the prefix of valid Fortran identifiers
        (e.g. ifeat, iflag, double, token, order, input).

        Exception: DO followed by digits (e.g. DO150) is split as DO + label
        (the label number), which is a common Fortran pattern for "DOnnn ...".

        Returns the split position (length of keyword), or 0 if no split found.
        """
        # Skip words containing underscores — they are deliberate compound
        # identifiers like dot_product, max_value, etc., not keyword+identifier
        # run-together artifacts from fixed-format line joining.
        if '_' in upper:
            return 0
        # Special case: DO + digits (e.g. DO150 I = ...)
        if upper.startswith("DO") and len(upper) > 2 and upper[2].isdigit():
            return 2  # split as DO + remainder (will be lexed as label)
        # Try longest keywords first to avoid false splits
        # Minimum keyword length is 4 to avoid splitting short keywords like
        # IF, DO, TO, GO, OR, IN that commonly prefix valid identifiers.
        for kw_len in range(min(len(upper), 12), 4, -1):
            prefix = upper[:kw_len]
            if (prefix in FORTRAN_KEYWORDS and prefix not in SOFT_KEYWORDS
                    and prefix not in FortranLexer._OPERATOR_KEYWORDS
                    and prefix not in FortranLexer._NON_SPLIT_KEYWORDS):
                suffix = upper[kw_len:]
                if suffix and (suffix[0].isalpha() or suffix[0] == '_'):
                    return kw_len
        return 0

    def _lex_number(self, text: str, start: int, line: int, col: int) -> tuple[Token, int]:
        """Lex a numeric literal (integer, real, double precision).
        Returns (token, end_pos) where end_pos is the index after the last consumed char.
        Whitespace within numeric literals is skipped (valid Fortran, e.g. "0. 0D0")."""
        i = start
        has_dot = False
        has_exp = False
        has_d = False

        def _skip_ws(pos):
            while pos < len(text) and text[pos] in ' \t':
                pos += 1
            return pos

        while i < len(text):
            if text[i].isspace():
                saved = i
                i = _skip_ws(i)
                if i >= len(text):
                    break
                nc = text[i]
                if nc.isdigit() or nc == '.' or nc in '+-':
                    continue  # whitespace was just a space between parts of the number
                i = saved
                break
            if text[i].isdigit():
                i += 1
                continue
            if text[i] == ".":
                if has_dot:
                    break
                nxt = _skip_ws(i + 1)
                if nxt < len(text):
                    next_c = text[nxt]
                    if next_c.isalpha() and next_c.upper() not in "ED":
                        break
                    if next_c.upper() in "ED":
                        k = nxt + 1
                        if k < len(text) and text[k] in "+-":
                            k += 1
                        if k >= len(text) or not text[k].isdigit():
                            break
                has_dot = True
                i += 1
                continue
            break

        end_pos = i
        exp_pos = i
        # Fortran does not allow whitespace inside numeric literals.
        # If there is whitespace between digits and E/D, the E/D starts
        # a separate token (e.g. CHARACTER*8 E1 → *8 + E1, not 8E1).
        if exp_pos < len(text) and text[exp_pos].upper() in "ED":
            i = exp_pos
            j = i + 1
            if j < len(text) and text[j] in "+-":
                j += 1
            if j < len(text) and text[j].isdigit():
                if text[i].upper() == "D":
                    has_d = True
                has_exp = True
                i = j
                while i < len(text) and text[i].isdigit():
                    i += 1
                end_pos = i

        kind_pos = end_pos
        while kind_pos < len(text) and text[kind_pos] in ' \t':
            kind_pos += 1
        if kind_pos < len(text) and text[kind_pos] == "_":
            i = kind_pos
            j = i + 1
            while j < len(text) and (text[j].isdigit() or text[j].isalpha()):
                j += 1
            end_pos = j

        val = ''.join(c for c in text[start:end_pos] if not c.isspace())

        if has_d:
            return Token(TokenKind.DOUBLE_LIT, val, line, col, self.source_file), end_pos
        elif has_dot or has_exp:
            return Token(TokenKind.REAL_LIT, val, line, col, self.source_file), end_pos
        else:
            return Token(TokenKind.INTEGER_LIT, val, line, col, self.source_file), end_pos

# ── Convenience function ───────────────────────────────────────────

def tokenize(source: str, source_file: str = "", free_format: bool = False) -> List[Token]:
    """Tokenize Fortran source code."""
    lexer = FortranLexer(source, source_file, free_format)
    return lexer.tokenize()
