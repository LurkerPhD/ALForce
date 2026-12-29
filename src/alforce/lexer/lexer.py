"""
Fortran lexical analyzer (tokenizer).

Handles both:
- Fixed format (F77): columns 1-72 code, 73+ ignored, column 6 continuation
- Free format (F90): & continuation, ! comments, no column restrictions

Tokens produced:
    KEYWORD, IDENTIFIER, INTEGER, REAL, DOUBLE, COMPLEX,
    STRING, OPERATOR, DELIMITER, LABEL, COMMENT, EOL, EOF
"""

from enum import Enum, auto
from dataclasses import dataclass
import re
from typing import List, Optional, Tuple


_IDENT_RE = re.compile(r"[A-Za-z0-9_]+")
_INT_FAST_RE = re.compile(r"[0-9]+")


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
    CPP_DIRECTIVE = auto()  # C preprocessor directive line (#ifdef/#else/#endif/...)
    OMP_DIRECTIVE = auto()  # OpenMP sentinelled directive (!$omp / c$omp / *$omp)
    GUARDED_FIELD_VALUE = auto()  # Internal SourceTokenDAG field-value arm
    EOL = auto()
    EOF = auto()


@dataclass
class Token:
    kind: TokenKind
    value: str
    line: int = 0
    col: int = 0
    source_file: str = ""

    def __repr__(self) -> str:
        return f"Token({self.kind.name}, '{self.value}', line={self.line}, col={self.col})"


# ── Blank-omitted END statements ───────────────────────────────────
#
# F2018 6.3.2.2 ¶3: "One or more blanks shall be used to separate adjacent
# keywords except in the following cases, where blanks are optional", and
# Table 6.2 lists exactly where.  That table is CLOSED — it is the whole
# authority for when two adjacent keywords may be written as one word, and
# this dict is its END-row subset, a row here only when the unspaced form
# is not already a single keyword of this lexer (ENDFILE, ENDIF, ENDDO,
# ENDSELECT, ENDWHERE, ENDFORALL, ENDASSOCIATE are).
#
# The table is also why a "does it start with END" test is wrong: ``endrec``,
# ``endfil``, ``enderr`` and ``endfile_`` are ordinary identifiers (F2018
# 5.5.2 — a statement keyword is not a reserved word), and ``REC``/``ERR``/
# ``FILE``/``UNIT``/``FMT``/``IOSTAT`` happen to be keywords, so a suffix
# test split ``ENDREC = 1`` into ``END`` + ``REC`` and ended the enclosing
# SUBROUTINE mid-body (measured: NASTRAN-95's mis/outmsc.f).
#
# ``ENDBLOCKDATA`` yields TWO words: Table 6.2 permits blanks to be omitted
# in ``END BLOCK DATA`` as well as in ``BLOCK DATA``, so the unspaced form
# splits into the same three tokens the spaced form produces.
_END_COMPOUND_WORDS = {
    # Table 6.2 row -> the keyword sequence the spaced form lexes as.
    "ENDTYPE": ("TYPE",),
    "ENDMODULE": ("MODULE",),
    "ENDSUBMODULE": ("SUBMODULE",),
    "ENDSUBROUTINE": ("SUBROUTINE",),
    "ENDFUNCTION": ("FUNCTION",),
    "ENDPROGRAM": ("PROGRAM",),
    "ENDINTERFACE": ("INTERFACE",),
    "ENDPROCEDURE": ("PROCEDURE",),
    "ENDBLOCK": ("BLOCK",),
    "ENDBLOCKDATA": ("BLOCK", "DATA"),
    "ENDCRITICAL": ("CRITICAL",),
    "ENDTEAM": ("TEAM",),
    "ENDENUM": ("ENUM",),
    # DEC STRUCTURE extensions (not standard Fortran, so not in Table 6.2).
    # Their block statements are keywords of this lexer, so the same
    # mechanism closes them; ``ENDUNION`` / ``ENDMAP`` need no entry because
    # UNION and MAP lex as identifiers and their parsers match on the
    # spelling.
    "ENDSTRUCTURE": ("STRUCTURE",),
}

# Table 6.2 SELECT-row subset: ``SELECT CASE`` and ``SELECT TYPE`` permit the
# separating blank to be omitted in both free and fixed source form.  Like
# ``_END_COMPOUND_WORDS``, these words remain legal identifiers (F2018 5.5.2),
# so ``_split_compound_select_statements`` rewrites them only when they appear
# at construct-statement start with a single balanced ``(...)`` selector tail.
_SELECT_COMPOUND_WORDS: dict[str, tuple[TokenKind, str]] = {
    "SELECTCASE": (TokenKind.IDENTIFIER, "CASE"),
    "SELECTTYPE": (TokenKind.KEYWORD, "TYPE"),
}


def ends_statement(tok: "Token") -> bool:
    """Does ``tok`` END a statement?

    The complement of :func:`_at_statement_start`: a statement ends at the end
    of the line or at a ``;`` separator, and at end of file (F2018 6.3.3.1
    "the end of a line or a semicolon ends a statement").  Both spellings are
    ordinary — ``type t; integer :: x; end type`` is one line holding three
    statements.

    Callers that decide a construct's SHAPE from what ends its header must ask
    this, not "is it EOL": asking only about the newline made a one-line
    ``TYPE name ; ...`` read as a ``TYPE`` output statement, which deleted the
    whole definition.
    """
    if tok.kind in (TokenKind.EOL, TokenKind.EOF):
        return True
    return tok.kind == TokenKind.DELIMITER and tok.value == ";"


def _at_statement_start(toks: List["Token"], idx: int) -> bool:
    """Is ``toks[idx]`` the first token of its statement?

    Statement boundaries are the EOL token and the ``;`` separator (F2018
    6.3.3.1: a semicolon ends a statement).  A statement label is the first
    token of the statement it labels, so a label counts as "start" for the
    token after it — a labelled ``100 ENDIF`` is an ordinary spelling.
    """
    if idx == 0:
        return True
    prev = toks[idx - 1]
    if prev.kind == TokenKind.EOL:
        return True
    if prev.kind == TokenKind.DELIMITER and prev.value == ";":
        return True
    if prev.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
        return _at_statement_start(toks, idx - 1)
    return False


def _at_construct_statement_start(toks: List["Token"], idx: int) -> bool:
    """True when ``toks[idx]`` starts a construct header (optionally labelled/named)."""
    if _at_statement_start(toks, idx):
        return True
    if (idx >= 2
            and toks[idx - 1].kind is TokenKind.DELIMITER
            and toks[idx - 1].value == ":"
            and toks[idx - 2].kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
            and _at_statement_start(toks, idx - 2)):
        return True
    return False


def _has_balanced_parenthesized_tail(toks: List["Token"], idx: int) -> bool:
    """True when ``toks[idx+1:]`` has the shape ``( <non-empty> ) <stmt-end>``.

    Used to disambiguate compound construct-header keywords (``DOWHILE``,
    ``SELECTCASE``, ``SELECTTYPE``) from ordinary array/function identifiers:
    only a statement whose entire tail is a single non-empty parenthesised
    group followed by EOL, EOF, or ``;`` qualifies (``SELECTCASE(1) = 5`` and
    ``INTEGER :: SELECTCASE(10)`` stay identifiers).
    """
    open_idx = idx + 1
    if open_idx >= len(toks):
        return False
    first = toks[open_idx]
    if first.kind is not TokenKind.DELIMITER or first.value != "(":
        return False
    depth = 0
    for k in range(open_idx, len(toks)):
        cur = toks[k]
        if cur.kind in (TokenKind.EOL, TokenKind.EOF):
            return False
        if cur.kind is TokenKind.DELIMITER:
            if cur.value == ";":
                return False
            if cur.value == "(":
                depth += 1
            elif cur.value == ")":
                depth -= 1
                if depth == 0:
                    if k == open_idx + 1:
                        return False
                    return k + 1 >= len(toks) or ends_statement(toks[k + 1])
    return False


def _only_optional_name_follows(toks: List["Token"], idx: int) -> bool:
    """Does only the END statement's optional construct NAME follow?

    ``ENDTYPE`` and ``ENDTYPE t`` are END statements; ``endtype = 5``,
    ``endtype(3) = 5`` and ``endtype%x`` are uses of a variable of that
    spelling, and gfortran compiles all three (measured).  So the test is the
    shape of the rest of the statement: at most one more token, and it is a
    NAME.
    """
    n = 0
    k = idx + 1
    while k < len(toks):
        nxt = toks[k]
        if nxt.kind in (TokenKind.EOL, TokenKind.EOF):
            return True
        if nxt.kind == TokenKind.DELIMITER and nxt.value == ";":
            return True
        n += 1
        if n > 1 or nxt.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return False
        k += 1
    return True


# ── Dotted operator vocabulary ──────────────────────────────────────
#
# F2018 R1003/R1023 spell a DEFINED operator ``. letter [letter]... .`` — the
# same lexical shape as an intrinsic dotted operator (``.EQ.``) and, in DEC
# code, as a structure-component separator (``pt.x``, ``r.a.b``).  With no
# types in hand the last two are genuinely ambiguous (gfortran's
# ``gfc_match_member_sep`` says as much in its own comment and falls back on
# the symbol table), so the lexer decides by the one lexical fact the source
# does give:
#
#   * an INTRINSIC spelling below is always the operator, glued or not;
#   * any OTHER ``.name.`` run is a defined operator only when it is
#     DELIMITED — a blank BESIDE it, on either side (``x .myop. y``,
#     ``.twice. a``), or the parenthesised operator spec of a declaration —
#     because a component reference is never written with a blank against
#     its dot (``pt.x``, ``pts(i).x``, ``r.a.b``) while an operator always
#     is.  A run glued to its neighbours on BOTH sides stays a component
#     separator, which is what keeps the DEC STRUCTURE cases
#     (structure_record.f90, gap_defined_operator_spelling_is_delimited.f90)
#     reading as member chains.
#
# The vocabulary is ONE table: ``_DOTTED_OPERATOR_BY_NAME`` (the space-tolerant
# spelling ``. AND .`` maps through the same names) is derived from it, and
# ``is_defined_operator`` below is the only other reader.  It used to be two
# hand-kept local tables rebuilt on every dot token, which is also why the set
# could not be consulted from outside the lexer.

INTRINSIC_DOTTED_OPERATORS = frozenset({
    ".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
    ".NOT.", ".AND.", ".OR.", ".EQV.", ".NEQV.",
    ".TRUE.", ".FALSE.",
})

#: ``{"EQ": ".EQ.", ...}`` — the name inside the dots, for the spelling the
#: source may pad (``. AND .`` ≡ ``.AND.``, see ``_lex_dotted_operator``).
_DOTTED_OPERATOR_BY_NAME = {s[1:-1]: s for s in INTRINSIC_DOTTED_OPERATORS}


def is_defined_operator(spelling: str) -> bool:
    """True when *spelling* names a DEFINED operator, not an intrinsic one.

    Asked by the expression parser, which must give a defined operator the
    precedence R1022 assigns it (looser than every intrinsic operator) and must
    not mistake ``.TRUE.``/``.FALSE.`` for one.  The answer is decided by the
    VOCABULARY alone — never by a list of the defined names, which is open by
    construction: any program may declare its own.
    """
    if len(spelling) < 3 or not spelling.startswith(".") \
            or not spelling.endswith("."):
        return False
    inner = spelling[1:-1]
    if not inner.isalpha():
        return False
    return inner.upper() not in _DOTTED_OPERATOR_BY_NAME


def operator_name(spelling: str) -> str:
    """The name an operator is declared UNDER as a generic.

    An operator has no identifier, so the standard declares it by its own
    spelling: ``INTERFACE OPERATOR(.myop.)`` at module level and ``generic ::
    operator(.myop.) => s`` in a type's CONTAINS section (F2018 R609/R1505,
    R450) both name the OPERATOR.  That spelling — lowercased, so every
    spelling of one operator compares equal — is the generic's name, and it is
    the same name for both forms: a reference writes the operator, not the
    specific, and the reference resolves against whichever declaration is in
    scope.  So the parsers that record a declaration and the layers that
    resolve a reference share this one rule rather than each re-deriving the
    spelling.

    ``spelling`` is the token's own text (``".MYOP."``, ``"+"``, ``"//"``).
    A name no declaration carries simply misses in the table it is looked up
    in, so nothing is filtered here — and nothing could be: a defined
    operator's name is the program's to choose.
    """
    if not spelling:
        return ""
    return f"operator({spelling.lower()})"


def _is_blank(ch: str) -> bool:
    """True when *ch* is insignificant horizontal whitespace (blank or tab)."""
    return ch in (" ", "\t")


def _is_delimited_operator_name(text: str, i: int, j: int) -> bool:
    """Whether the dot run ``text[i:j+1]`` is DELIMITED — a defined operator
    rather than the DEC structure-component separator glued into a designator.

    Two spellings are delimited, and they are the two the module's table
    describes:

    * a blank beside the run (``x .myop. y``, ``.twice. a``).  Free-form
      blanks are insignificant, so a defined operator is normally written
      this way and a component reference never is;
    * the parenthesised operator SPEC, ``OPERATOR(.myop.)`` /
      ``ASSIGNMENT(.myop.)`` — here the run is glued to the parens of the
      spec, which is the only other place a defined-operator name may appear.

    Everything else is the designator glue: ``pt.x``, ``pts(i).x``,
    ``r.a.b`` — the DEC member chains ``structure_record.f90`` and
    ``gap_defined_operator_spelling_is_delimited.f90`` pin.  The two readings
    are genuinely ambiguous in the GLUED spelling alone (gfortran's
    ``gfc_match_member_sep`` resolves it against the symbol table), which is
    why that spelling stays a member chain here; a program that wants the
    operator writes it delimited, exactly as the standard and the corpus do.

    A DIGIT after the closing dot settles it lexically: a component name is
    an identifier and can never start with one, so ``.my.2`` is the unary
    defined operator applied to the literal ``2``, never a member chain
    (gap_dg_use_10 writes ``if (.my.2 /= -2 ...)``).
    """
    pre = text[i - 1] if i else " "
    post = text[j + 1] if j + 1 < len(text) else " "
    if _is_blank(pre) or _is_blank(post):
        return True
    if post.isdigit():
        return True
    return pre == "(" and post == ")"


# ── OpenMP sentinelled directives ──────────────────────────────────

#: The sentinels that turn the rest of the line into a DIRECTIVE (F2018 6.2).
#: ``!$omp`` is the free-form (and the only F90) spelling; ``c$omp`` and
#: ``*$omp`` are the fixed-form ones, whose letters sit in columns 1-5 where a
#: comment would otherwise begin.  The list is a table rather than an if-chain
#: because the SAME question — "is this line an OpenMP directive, and what is
#: its payload?" — is asked by both lexer branches, by the fixed-form
#: preprocessor (which would drop the line as a comment first) and by the
#: build-side scan that decides whether the corpus needs the OpenMP flags.
OMP_SENTINELS = ("!$omp", "c$omp", "*$omp")


def omp_directive(line: str) -> Optional[Tuple[str, str]]:
    """``(payload, marker)`` when *line* is an OpenMP directive, else None.

    ``marker`` is the continuation marker the sentinel CARRIES: ``"$"``
    (``!$omp$ ...``, and the fixed form's column-6 ``!$OMP$``) or ``"&"``
    (``!$omp& ...`` / ``!$omp & ...``, the OpenMP free-form continuation
    spelling), optionally separated from the sentinel by whitespace.  It is
    ``""`` when the line has no marker and starts a directive instead — the
    distinction cannot be recovered from the payload alone, and the forms are
    all in use.  Note the trailing ``&`` that continues a directive onto the
    next line stays part of the payload; this marker describes the sentinel
    itself.

    Whitespace may precede the sentinel: gfortran and ifort both accept an
    indented ``!$omp`` in free form, and real corpora write it that way
    (``test-drive`` indents it inside a subroutine).
    """
    s = line.lstrip()
    lowered = s.lower()
    for sentinel in OMP_SENTINELS:
        if not lowered.startswith(sentinel):
            continue
        tail = s[len(sentinel):]
        if not tail:
            return "", ""
        if tail[0] in "$&":
            return tail[1:].strip(), tail[0]
        if tail[0] in " \t":
            body = tail.lstrip(" \t")
            if body.startswith(("$", "&")):
                return body[1:].strip(), body[0]
            return tail.strip(), ""
        # ``!$ompif`` is not a directive spelling.
        return None
    return None


def omp_directive_payload(line: str) -> Optional[str]:
    """The payload of the OpenMP directive *line*, or ``None``.

    ``None`` means the line is not an OpenMP directive (a plain comment, a
    ``!$`` conditional-compilation line, a statement).  A returned STRING is
    the directive's text with the sentinel removed — possibly empty (a
    sentinel with nothing after it, or a bare ``!$omp$`` continuation).
    """
    found = omp_directive(line)
    return None if found is None else found[0]


def is_omp_directive(line: str) -> bool:
    """Is *line* an OpenMP sentinelled directive?"""
    return omp_directive(line) is not None


# ── Fortran keywords ───────────────────────────────────────────────

FORTRAN_KEYWORDS = {
    # Program units
    "PROGRAM", "SUBROUTINE",
    "PROCEDURE", "FUNCTION", "BLOCK", "DATA", "END",
    "MODULE", "SUBMODULE", "USE", "CONTAINS", "INTERFACE", "RECURSIVE",
    # Types
    "INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL",
    "CHARACTER", "DOUBLECOMPLEX", "DOUBLEPRECISION", "TYPE", "CLASS",
    "SEQUENCE", "KIND", "LEN",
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
    "ASSOCIATE", "ENDASSOCIATE",
    "RETURN", "STOP", "CALL",
    # I/O
    "READ", "WRITE", "PRINT", "OPEN", "CLOSE", "REWIND",
    "BACKSPACE", "ENDFILE", "FLUSH", "INQUIRE", "FORMAT",
    # Attributes / specifiers
    "IN", "OUT", "INOUT", "ONLY", "OPERATOR", "ASSIGNMENT",
    "RESULT", "PURE", "ELEMENTAL", "IMPURE", "STAT", "ALLOCATE", "DEALLOCATE",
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
    # ABSTRACT prefixes a KEYWORD (``ABSTRACT INTERFACE``, R1506).  Without
    # it here the stepwise soft-keyword merge swallowed the following
    # keyword and the statement lexed as ONE identifier
    # (``abstractinterface``), so the block was never recognized and its
    # dummy declarations fell into the enclosing scope (see the parser's
    # ABSTRACT INTERFACE arm).
    "ABSTRACT",
    # RANK prefixes the KEYWORD ``DEFAULT`` in a SELECT RANK branch
    # (``RANK DEFAULT``, F2018 R1150).  Without it the keyword-join rule
    # below swallowed the following keyword and the branch lexed as ONE
    # identifier (``rankdefault``), so the branch was parsed as a statement.
    "RANK",
}


_FIXED_NONMERGE_WORDS = frozenset({
    "IMPORT", "VALUE", "PROTECTED", "CONTIGUOUS", "ASYNCHRONOUS",
    "ENUM", "ENUMERATOR", "BIND", "CODIMENSION", "PASS", "NOPASS",
    "DEFERRED", "NON_OVERRIDABLE", "GENERIC", "FINAL", "EXTENDS", "IS",
    "CONCURRENT", "ONLY", "ABSTRACT",
    "ERROR", "NON_RECURSIVE", "RESULT", "CRITICAL", "SYNC", "CHANGE", "TEAM",
})

# Type-specifier keywords that may still open a legacy colon-less initialized
# declaration in fixed form (e.g. ``integer lbmsct = 1`` in RealFem.f /
# overload.f), so they must not merge with a following identifier at statement
# start (or after ``DOUBLE`` for ``DOUBLE PRECISION``).
_FIXED_TYPE_DECL_KEYWORDS = frozenset({
    "INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL",
    "CHARACTER", "BYTE", "DOUBLEPRECISION", "DOUBLECOMPLEX",
})


# Every word that may OPEN a statement, wherever it sits in the source line.
# The three tables above answer different questions (statement keywords,
# context-dependent keywords, fixed-form non-merge spellings), so a consumer
# asking "can this word begin a statement?" must read all three — a table
# missing from the union is a statement opener its caller will not recognise.
# ``source_normalization._column1_opens_free_statement`` is the consumer: a
# column-1 ``C``/``c``/``*`` line is fixed-comment evidence only when it is
# not a statement, and a missing word there misclassifies the whole file.
STATEMENT_OPENING_KEYWORDS = frozenset(
    FORTRAN_KEYWORDS | SOFT_KEYWORDS | _FIXED_NONMERGE_WORDS)


class FortranLexer:
    """Lexer for Fortran 77/90 source code."""

    def __init__(self, source: str, source_file: str = "", free_format: bool = False) -> None:
        self.source = source
        self.source_file = source_file
        self.free_format = free_format
        self.pos = 0
        self.line = 1
        self.col = 1
        self.tokens: List[Token] = []
        self._continuation = False
        self._has_fixed_continuation: bool = False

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
        self._split_compound_end_statements()
        self._split_compound_select_statements()
        self._split_fixed_dowhile_statements()
        return self.tokens

    def _split_compound_end_statements(self) -> None:
        """Rewrite ``ENDTYPE`` / ``ENDMODULE`` / ... as ``END`` + ``TYPE``.

        Fortran spells a construct's END statement two ways — ``END TYPE``
        and ``ENDTYPE`` are the same statement (this is the one place the
        language lets a blank stand or go inside a keyword pair).  The
        two-word spelling already lexes as the END keyword followed by the
        construct keyword, which is what every block parser matches; the
        one-word spelling lexed as a plain IDENTIFIER, so the block was never
        closed and its remainder leaked into the enclosing scope.

        Measured (gap_dg_typebound_proc_35): ``endtype`` after the module's
        first derived type left that type OPEN, so the following ``type :: P2``
        and every later declaration became MEMBERS of P1 — a member whose
        Fortran type is a bare ``TYPE`` with no name, which
        ``type_mapping`` correctly refuses ("no C++ type for Fortran base
        'TYPE'") and the pipeline crashed on.  ``endtype`` is exactly how
        gcc's own gfortran.dg sources write it, and both reference compilers
        accept it (checked with gfortran), so it is source syntax this
        lexer must recognize, not something to diagnose.

        WHY A POST-PASS AND WHY THE SHAPE TEST.  Fortran has no reserved
        words, so ``endtype`` is ALSO a legal variable name — gfortran
        compiles ``integer :: endtype / endtype = 5`` — and a lexical
        "split anything starting with END" rule would corrupt it.  What
        tells the two apart is the shape of the STATEMENT: an END statement
        is the word alone (``ENDTYPE``) or the word plus the construct's
        optional name (``ENDTYPE t``), while a use of the variable has a
        ``=``, ``(``, ``%`` or an operator after it.  The word is only
        considered at statement start, so ``x = endtype`` never matches.
        """
        toks = self.tokens
        if not any(
                tok.kind is TokenKind.IDENTIFIER
                and len(tok.value) >= 5
                and tok.value[0] in "eE"
                and tok.value.upper() in _END_COMPOUND_WORDS
                for tok in toks):
            return
        out: List[Token] = []
        for idx, tok in enumerate(toks):
            head = (_END_COMPOUND_WORDS.get(tok.value.upper())
                    if (tok.kind is TokenKind.IDENTIFIER
                        and len(tok.value) >= 5
                        and tok.value[0] in "eE")
                    else None)
            if head is None or not _at_statement_start(toks, idx):
                out.append(tok)
                continue
            if not _only_optional_name_follows(toks, idx):
                out.append(tok)
                continue
            out.append(Token(TokenKind.KEYWORD, "END", tok.line, tok.col,
                             tok.source_file))
            for k, word in enumerate(head):
                out.append(Token(TokenKind.KEYWORD, word, tok.line,
                                 tok.col + 3 + k * (len(word) + 1),
                                 tok.source_file))
        self.tokens = out

    def _split_compound_select_statements(self) -> None:
        """Rewrite ``SELECTCASE(...)`` / ``SELECTTYPE(...)`` as ``SELECT`` + keyword.

        F2018 6.3.2.2 Table 6.2 permits omitting the blank between ``SELECT``
        and ``CASE`` / ``TYPE`` in both free and fixed source form.  Because
        ``SELECTCASE`` and ``SELECTTYPE`` are also legal identifiers (F2018
        5.5.2), rewriting requires construct-statement-start position (allowing
        a label and/or construct name) and a balanced non-empty ``(...)``
        selector ending the statement.
        """
        toks = self.tokens
        if not any(
                tok.kind is TokenKind.IDENTIFIER
                and len(tok.value) == 10
                and tok.value[0] in "sS"
                and tok.value.upper() in _SELECT_COMPOUND_WORDS
                for tok in toks):
            return
        out: List[Token] = []
        for idx, tok in enumerate(toks):
            second = (
                _SELECT_COMPOUND_WORDS.get(tok.value.upper())
                if (tok.kind is TokenKind.IDENTIFIER
                    and len(tok.value) == 10
                    and tok.value[0] in "sS")
                else None
            )
            if (second is not None
                    and _at_construct_statement_start(toks, idx)
                    and _has_balanced_parenthesized_tail(toks, idx)):
                kind2, word2 = second
                out.append(Token(TokenKind.KEYWORD, "SELECT", tok.line, tok.col,
                                 tok.source_file))
                out.append(Token(kind2, word2, tok.line, tok.col + 6,
                                 tok.source_file))
                continue
            out.append(tok)
        self.tokens = out

    def _split_fixed_dowhile_statements(self) -> None:
        """Rewrite fixed-form ``DOWHILE(...)`` statements as ``DO`` + ``WHILE``.

        In fixed source form, blanks are insignificant outside character
        contexts (F2018 6.3.3.1), so ``DOWHILE(cond)`` is the same statement
        as ``DO WHILE (cond)``.  Free source form does not permit omitting the
        blank between ``DO`` and ``WHILE`` (F2018 Table 6.2), so this pass is
        strictly fixed-form only.

        ``DOWHILE`` is also a legal identifier (F2018 5.5.2), so the rewrite
        requires statement-start position (allowing a label and/or construct
        name) and a balanced non-empty ``(...)`` tail ending the statement.
        """
        if self.free_format:
            return
        toks = self.tokens
        if not any(
                tok.kind is TokenKind.IDENTIFIER
                and len(tok.value) == 7
                and tok.value[0] in "dD"
                and tok.value.upper() == "DOWHILE"
                for tok in toks):
            return
        out: List[Token] = []
        for idx, tok in enumerate(toks):
            if (tok.kind is TokenKind.IDENTIFIER
                    and len(tok.value) == 7
                    and tok.value[0] in "dD"
                    and tok.value.upper() == "DOWHILE"
                    and _at_construct_statement_start(toks, idx)
                    and _has_balanced_parenthesized_tail(toks, idx)):
                out.append(Token(TokenKind.KEYWORD, "DO", tok.line, tok.col,
                                 tok.source_file))
                out.append(Token(TokenKind.KEYWORD, "WHILE", tok.line,
                                 tok.col + 2, tok.source_file))
                continue
            out.append(tok)
        self.tokens = out

    # ── Fixed format tokenization ──────────────────────────────

    def _tokenize_fixed_format(self) -> None:
        """Tokenize F77 fixed-format source."""
        lines = self.source.split("\n")
        n = len(lines)
        #: True when the previous logical line was an OpenMP directive, so a
        #: sentinel line carrying a column-6 continuation marker continues it
        #: instead of being a commented line.
        prev_was_omp = False

        for idx, raw_line in enumerate(lines):
            self.col = 1
            if not raw_line.strip():
                self.line += 1
                continue

            # An OpenMP sentinelled directive is NOT a comment (F2018 6.2),
            # and the fixed-form spellings put their sentinel (`c$omp`,
            # `*$omp`) exactly where the comment rule below looks.  It has to
            # be recognised first, or the directive is thrown away as
            # commentary and the loop the source asked to be parallel runs
            # serially with nothing to show for it.  The token's value is the
            # PAYLOAD (sentinel removed); the preprocessor has already joined
            # any column-6 continuations onto this line (`!$OMP$ PRIVATE(...)`
            # continues a `!$OMP` directive).
            omp_line = (omp_directive(raw_line)
                        if raw_line.lstrip()[:1] in "!cC*" else None)
            if omp_line is not None and omp_line[1] and not prev_was_omp:
                # A marked sentinel line that does not continue an OpenMP
                # directive is commentary to the compiler, not a directive.
                omp_line = None
            if omp_line is not None:
                self.tokens.append(Token(
                    TokenKind.OMP_DIRECTIVE, omp_line[0],
                    self.line, 1, self.source_file))
                self.tokens.append(Token(
                    TokenKind.EOL, "\n", self.line, 72, self.source_file))
                prev_was_omp = True
                self.line += 1
                continue

            # In F77 fixed format, C/c/* in column 1 ALWAYS indicates a comment.
            if len(raw_line) >= 1 and raw_line[0] in "Cc*":
                self.line += 1
                continue

            # A cpp directive (``#`` in COLUMN 1) is not Fortran source: the C
            # preprocessor consumes it before fixed-form's label/continuation
            # columns apply, so the first six columns must NOT be treated as a
            # label field.  Without this the line reaches ``stmt_text =
            # line[6:]`` below and ``#if defined(_OPENMP)`` is truncated to
            # ``fined(_OPENMP)`` — parsed as a reference to an array named
            # ``fined``.  The guard then vanished from the emitted C++ while
            # its BODY (Fortran in the source, C++ in the output) survived,
            # inverting the meaning: an OpenMP-free build emitted the guarded
            # ``OMP_GET_NUM_THREADS()`` call and failed to link
            # (src/iparam2stage.F; the same truncation is documented on
            # ``step2_preproc._is_cpp_directive``).
            #
            # Only column 1 counts — that is where the standard requires the
            # directive's ``#``, and it keeps this from misfiring on a ``#``
            # inside a character literal in the statement field.  The token
            # carries the whole line verbatim so the C++ compiler performs the
            # same branch cut (the free-format branch does the same).
            if raw_line[0] == "#":
                self.tokens.append(Token(
                    TokenKind.CPP_DIRECTIVE, raw_line.rstrip("\n"),
                    self.line, 1, self.source_file))
                self.tokens.append(Token(
                    TokenKind.EOL, "\n", self.line, 72, self.source_file))
                self.line += 1
                continue

            line = self._strip_fixed_inline_comment(raw_line)

            # Tabs were already expanded (per compiler rules) and the line was
            # truncated at column 72 by the fixed-format preprocessor
            # (step2_preproc._join_fixed_format).  The only tabs that can
            # survive here are literal tab characters inside string literals,
            # which the tokenizer preserves.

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
                has_cont = self._next_is_fixed_continuation(lines, idx, n)
                self._has_fixed_continuation = has_cont
                self._tokenize_line(stmt_text, start_col=7)
                self._has_fixed_continuation = False
                prev_was_omp = False
                # Emit EOL at the end of a logical statement (i.e. the final
                # physical continuation line).
                if not has_cont:
                    self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 72, self.source_file))

            self.line += 1

    @staticmethod
    def _next_is_fixed_continuation(lines: List[str], idx: int, n: int) -> bool:
        """True when the next non-comment line is a fixed-format continuation."""
        scan_idx = idx + 1
        while scan_idx < n:
            scan_line = lines[scan_idx]
            # A column-1 `#` is a C preprocessor directive, not Fortran
            # source (the C preprocessor consumes it before the Fortran
            # column rules apply), so it can never carry a continuation
            # marker either.  It is skipped like a comment rather than
            # returned on: the directive line itself is transparent to the
            # continuation question, and reading column 6 of `#endif` — the
            # character `f` — as a marker suppressed the EOL of the
            # statement before it, so the parser's `skip_to_eol()` walked
            # over the directive and dropped it (`use omp_lib` / `#endif`
            # / `IMPLICIT NONE`).
            if scan_line and scan_line[0] in "Cc*!#":
                scan_idx += 1
                continue
            # Non-comment line: continuation marker lives in column 6.
            return len(scan_line) >= 6 and scan_line[5] not in " 0\t"
        return False

    def _strip_fixed_inline_comment(self, line: str) -> str:
        """Strip an inline ``!`` comment outside strings/Hollerith constants."""
        if "!" not in line:
            return line
        comment_pos = -1
        in_string = False
        sq = ""
        ci = 0
        while ci < len(line):
            ch = line[ci]
            if in_string:
                if ch == sq:
                    if ci + 1 < len(line) and line[ci + 1] == sq:
                        ci += 2  # doubled quote → skip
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
                # Hollerith: <digits>H<chars>.  Fixed-form blanks between the
                # digit count and H are insignificant ("4 HRCOV" == "4HRCOV"),
                # but a digit following '*' (CHARACTER*3 hols) is a kind/length
                # suffix, not a Hollerith marker.
                digit_start = ci
                while ci < len(line) and line[ci].isdigit():
                    ci += 1
                count_str = line[digit_start:ci]
                if not (digit_start > 0 and line[digit_start - 1] == '*'):
                    while ci < len(line) and line[ci] in ' \t':
                        ci += 1
                if ci < len(line) and line[ci].upper() == "H":
                    count = int(count_str) if count_str.isdigit() else 0
                    ci += 1  # skip 'H'
                    end = ci + count
                    while ci < end and ci < len(line):
                        ci += 1  # skip Hollerith content (no ! inside)
            else:
                ci += 1
        if comment_pos >= 0:
            return line[:comment_pos]
        return line

    # ── Free format tokenization ───────────────────────────────

    def _flush_free_line(self, buffer: str) -> None:
        """Tokenize a completed free-format logical line and emit an EOL token."""
        self._tokenize_line(buffer)
        self.tokens.append(Token(TokenKind.EOL, "\n", self.line, 1, self.source_file))

    def _tokenize_free_format(self) -> None:
        """Tokenize F90 free-format source."""
        lines = self.source.split("\n")
        buffer = ""
        #: A sentinelled directive that may still be continued.  Kept apart
        #: from `buffer` because a directive is not a Fortran statement: it
        #: never joins a statement's logical line, and a statement never
        #: joins it.  See `_join_omp_line` for the join rule.
        omp_buffer = ""
        #: True when the previous directive line ended in `&` (or carried the
        #: payloadless `!$omp$` marker), i.e. the next line continues it.
        omp_continues = False
        #: Flushing waits until the next Fortran statement, so keep the
        #: directive's first physical line instead of stamping the flush line.
        omp_start_line: int | None = None

        for raw_line in lines:
            self.col = 1

            stripped = raw_line.strip()

            # Skip empty lines.  A blank line may sit between a trailing-&
            # line and its continuation (gfortran/ifort ignore it), so a
            # pending continuation buffer must be preserved — flushing here
            # would truncate the logical line (gap_fmt_blank_line_continuation).
            if not stripped:
                self.line += 1
                continue

            # An OpenMP sentinelled directive is a STATEMENT, not a comment
            # (F2018 6.2) — reading it as one silently deletes a parallelism
            # requirement the source stated.  Recognised before the comment
            # branch below, which matched every `!` line.
            omp_line = omp_directive(raw_line) if stripped[0] in "!cC*" else None
            if omp_line is not None and "!" in omp_line[0]:
                # The sentinel's own `!` was removed by `omp_directive`; any
                # `!` left in the payload is an inline comment.  Strip it so a
                # trailing `&` before the comment still continues the line.
                omp_line = (self._remove_inline_comments(omp_line[0]), omp_line[1])
            # An ampersand MARKER line (`!$omp& clause`) only continues an
            # OpenMP directive whose previous line asked to be continued with
            # a trailing `&`.  On its own gfortran treats it as a commented
            # line ("neither is followed by a space nor is a continuation
            # line"), so an orphan must not start or join a directive.
            if omp_line is not None and omp_line[1] == "&" and not omp_continues:
                omp_line = None
            if omp_line is not None:
                omp_buffer, omp_continues, omp_start_line = self._join_omp_line(
                    omp_buffer, omp_continues, omp_start_line, *omp_line)
                self.line += 1
                continue

            # A whole-line comment is skipped WITHOUT touching the pending
            # continuation buffer.  The two are independent: a comment carries
            # no tokens, so it neither continues a logical line nor ends one.
            # Letting it fall through instead is how a legitimate Fortran
            # statement gets truncated — the line cleans down to the empty
            # string, the `else` arm below appends that and FLUSHES, and the
            # statement assembled so far is emitted on its own:
            #
            #     IF((A) .OR. (B) .OR.                &
            #        ! (E) .OR.                       <- legal, and ignored
            #        (WN)) THEN
            #
            # parsed as `IF((A) .OR. (B) .OR.` — "Expected DELIMITER".  The
            # same shape is live in MYSTRAN (`Source/LK9/LINK9/LINK9.f90`),
            # so a flush here costs that corpus a translation unit.  (An
            # `!$omp` line never reaches this branch: the sentinel check
            # above took it.)
            if stripped.startswith("!"):
                self.line += 1
                continue

            # A directive in flight ENDS here: what follows is a statement,
            # and a statement cannot continue a directive.
            if omp_buffer:
                self._flush_omp_directive(
                    omp_buffer, omp_start_line if omp_start_line is not None else self.line)
                omp_buffer, omp_continues, omp_start_line = "", False, None

            # C preprocessor directive (#ifdef/#ifndef/#else/#endif/#define/
            # #include ...) — carry the whole line verbatim so it can be
            # inherited into the generated C++ (the C++ compiler then performs
            # the same branch cut).  Must be recognised before generic
            # tokenization, which would otherwise split it into '#' + junk
            # tokens that the parser drops, losing the branch structure
            # (gap_cpp_conditional_branch).
            if stripped.startswith("#"):
                self.tokens.append(Token(
                    TokenKind.CPP_DIRECTIVE, raw_line.rstrip("\n"),
                    self.line, 1, self.source_file))
                self.tokens.append(Token(
                    TokenKind.EOL, "\n", self.line, 72, self.source_file))
                self.line += 1
                continue

            # Remove inline comments (but not inside strings).  A character
            # literal may begin on an EARLIER physical line — the pending
            # logical line is that state, so the `!` on this line must be
            # tested against the literal the buffer already opened, not
            # against a detection that starts fresh here (gap_dg_Wall:
            # `"Hello, &` / `world!"` lost the closing quote, and the
            # literal's value became `"Hello, world`).
            cleaned = self._remove_inline_comments(
                stripped, *self._string_state_at_end(buffer))

            # A trailing '&' continues the statement onto the next
            # physical line; a leading '&' resumes the previous line
            # without an intervening blank.  The two markers are
            # independent — one line can carry BOTH (a character literal
            # spanning three physical lines, e.g. EIG_SUMMARY FORMAT
            # 94202) — so the trailing state must be read from the raw
            # line and the leading marker stripped separately; an
            # if/elif chain keeps the leading '&' inside the string
            # (gap_fmt_chain_cont_double_amp).
            trailing = cleaned.endswith("&")
            if stripped.startswith("&"):
                cleaned = cleaned[1:]
            if trailing:
                buffer += cleaned[:-1]
            else:
                buffer += cleaned
                self._flush_free_line(buffer)
                buffer = ""
            self.line += 1

        if omp_buffer:
            self._flush_omp_directive(
                omp_buffer, omp_start_line if omp_start_line is not None else self.line)
        if buffer:
            self._flush_free_line(buffer)

    def _join_omp_line(self, buffer: str, continues: bool,
                       start_line: int | None, payload: str,
                       marker: str) -> Tuple[str, bool, int | None]:
        """Fold one sentinelled directive line into *buffer*.

        A directive spans physical lines the same way a statement does, and a
        trailing ``&``, the sentinel-carried ``&`` marker (``!$omp& clause``,
        ``!$omp & clause``) and the ``$`` marker all mean "this line
        continues the one before" — a real corpus uses one form for the first
        line and another for the ones after (LAPACK's ``!$OMP ...`` /
        ``!$OMP$ ...`` chains; OpenMP's ``!$omp ... &`` / ``!$omp& ...``
        free-form pair).  A sentinel with a payload that neither continues nor
        is continued STARTS a new directive; the pending one is emitted first,
        so `!$omp end task` followed by `!$omp task` stays two directives.

        Returns the new ``(buffer, continues, start_line)``.
        """
        piece = payload[:-1].rstrip() if payload.endswith("&") else payload
        #: Does THIS line continue the directive in flight?  The `$` marker
        #: joins on its own (existing corpus spelling); the `&` marker is a
        #: continuation only of a line that asked to be continued.
        joining = continues or marker == "$" or payload.endswith("&") or payload == ""
        if buffer and not joining:
            self._flush_omp_directive(
                buffer, start_line if start_line is not None else self.line)
            buffer, start_line = "", None
        if not buffer:
            start_line = self.line
        buffer = f"{buffer} {piece}" if buffer and piece else buffer + piece
        if not buffer:
            # A continuation marker with nothing accumulated: there is no
            # directive to continue, so emit the empty directive rather than
            # silently swallow the line.
            self._flush_omp_directive(
                buffer, start_line if start_line is not None else self.line)
            return "", False, None
        return buffer, payload.endswith("&") or payload == "", start_line

    def _flush_omp_directive(self, payload: str, line: int) -> None:
        """Emit a completed OpenMP directive as its own logical line."""
        self.tokens.append(Token(
            TokenKind.OMP_DIRECTIVE, payload, line, 1, self.source_file))
        self.tokens.append(Token(
            TokenKind.EOL, "\n", line, 72, self.source_file))

    @staticmethod
    def _string_state_at_end(text: str) -> Tuple[bool, str]:
        """Return ``(in_string, quote)`` after scanning *text*.

        A free-form character literal may span physical lines, so whether a
        `!` opens a comment on a continuation line depends on a quote the
        pending logical line already opened.  That pending line is the state:
        scanning it answers the question without a side table.
        """
        quote = ""
        i = 0
        while i < len(text):
            c = text[i]
            if quote:
                if c == quote:
                    if i + 1 < len(text) and text[i + 1] == quote:
                        i += 2
                        continue
                    quote = ""
            elif c in "'\"":
                quote = c
            i += 1
        return bool(quote), quote

    def _remove_inline_comments(self, line: str, in_string: bool = False,
                                string_char: str = "") -> str:
        """Remove inline ! comments, being careful of strings.

        *in_string* / *string_char* carry the state of a character literal
        opened on an earlier physical line (see `_string_state_at_end`).
        """
        if "!" not in line:
            return line.rstrip()
        result = []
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

    def _lex_string_literal(self, text: str, i: int, line: int, col: int) -> int:
        """Lex a '...' / "..." string literal; returns next index."""
        quote = text[i]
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
            return j2 + 1
        # The same nonstandard SUFFIX spelling for the other two radices
        # (``'234'o`` / ``'111'b``, gap_dg_boz_6).  Emitted in the PREFIX
        # spelling those token kinds are read in, so the one reader
        # (``parse_literal``) needs no second form.  The letter must be
        # ADJACENT: unlike the hex case above, a following identifier is
        # ordinary source here (``... 'a') b = 1``).
        if j + 1 < len(text) and text[j + 1].upper() in ("O", "B", "Z"):
            _suffix = text[j + 1].upper()
            _kind = {"O": TokenKind.OCTAL_LIT, "B": TokenKind.BINARY_LIT,
                     "Z": TokenKind.HEX_LIT}[_suffix]
            self.tokens.append(Token(
                _kind, _suffix + str_val, line, col,
                self.source_file))
            return j + 2
        self.tokens.append(Token(TokenKind.STRING_LIT, str_val, line, col, self.source_file))
        return j + 1

    def _after_type_star_spec(self) -> bool:
        """True when preceding tokens end with a ``<type-spec> *`` prefix."""
        toks = self.tokens
        if (len(toks) < 2
                or toks[-1].kind is not TokenKind.OPERATOR
                or toks[-1].value != "*"
                or toks[-2].kind is not TokenKind.KEYWORD):
            return False
        kw = toks[-2].value
        return kw != "DOUBLE" and kw in _FIXED_TYPE_DECL_KEYWORDS

    def _lex_hollerith(self, text: str, i: int, line: int, col: int) -> Optional[int]:
        """Lex an nH... Hollerith constant; returns next index or None."""
        if not text[i].isdigit():
            return None
        if self._after_type_star_spec():
            return None
        j = i
        while j < len(text) and text[j].isdigit():
            j += 1
        # Fixed-form Fortran treats blanks as insignificant between the
        # digit count and the H descriptor ("4 HRCOV" == "4HRCOV").
        # In free-form Fortran (F2018 6.3.2.2), blanks are significant token
        # separators and cannot appear within a lexical token, so whitespace
        # between digits and 'H'/'h' keeps them separate tokens (e.g. a
        # statement label ``61 h = ...`` or a DO label ``DO 10 h = 1, n``).
        k = j
        if not self.free_format:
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
            return h_end
        return None

    def _lex_identifier(self, text: str, i: int, line: int, col: int) -> int:
        """Lex an identifier/keyword token; returns next index."""
        m = _IDENT_RE.match(text, i)
        j = m.end() if m is not None else i
        raw_word = text[i:j]
        raw_up = raw_word.upper()
        if raw_up in FORTRAN_KEYWORDS:
            if not self.free_format and j < len(text) and text[j] in (" ", "\t"):
                merged_end = self._fixed_keyword_lhs_end(text, j, raw_up)
                if merged_end > j:
                    word = text[i:merged_end].replace(" ", "").replace("\t", "")
                    self.tokens.append(Token(
                        TokenKind.IDENTIFIER, word, line, col,
                        self.source_file))
                    return merged_end
            self.tokens.append(Token(
                TokenKind.KEYWORD, raw_up, line, col,
                self.source_file))
            return j
        if j >= len(text) or (text[j] != " " and text[j] != "\t"):
            if len(raw_up) > 2 and raw_up[0] == "D" and raw_up[1] == "O" and raw_up[2].isdigit():
                split_i = self._emit_keyword_split(raw_up, raw_word, line, col, i, j)
                if split_i >= 0:
                    return split_i
            self.tokens.append(Token(TokenKind.IDENTIFIER, raw_word, line, col, self.source_file))
            return j

        # Extend across internal spaces when the next segment is a keyword
        # or digit suffix (Fortran treats them as part of the same name).
        j, _initial_j = self._extend_identifier_merge(text, i, j)
        word, upper, j = self._finalize_identifier_word(text, i, j, _initial_j)

        if upper in FORTRAN_KEYWORDS:
            self.tokens.append(Token(TokenKind.KEYWORD, upper, line, col, self.source_file))
            return j

        split_i = self._emit_keyword_split(upper, word, line, col, i, j)
        if split_i >= 0:
            return split_i

        # NOTE: there is deliberately NO "split anything starting with END"
        # rule here.  Fortran has no reserved words (F2018 6.3.3), so
        # ``endrec``, ``endfil``, ``enderr`` and ``endfile_`` are ordinary
        # identifiers — and ``REC``/``ERR``/``FILE``/``UNIT``/``FMT``/
        # ``IOSTAT`` are all I/O specifier keywords, so a suffix test split
        # ``ENDREC = 1`` into ``END`` + ``REC`` and ended the enclosing
        # SUBROUTINE in the middle of its body (measured: NASTRAN-95's
        # mis/outmsc.f, whose remaining 240 lines leaked out as six
        # synthetic ``implied_program`` units).
        #
        # The unspaced END statement (``ENDMODULE m``, ``ENDTYPE t``) is
        # recognised by ``_split_compound_end_statements``, which asks the
        # shape of the whole statement against the construct whitelist
        # ``_END_COMPOUND_WORDS`` — the one authority for this decision, and
        # the reason a construct keyword alone is not sufficient evidence.

        self.tokens.append(Token(TokenKind.IDENTIFIER, word, line, col, self.source_file))
        return j

    def _fixed_keyword_lhs_end(self, text: str, j: int, raw_up: str) -> int:
        """Return merged identifier end when a fixed-form keyword opens an assignment LHS.

        In fixed-form Fortran, blanks are insignificant outside character
        contexts (F2018 6.3.3.1), so ``then nfails = ...`` or ``in dex = ...``
        is one variable identifier when followed by ``=`` / ``=>`` (optionally
        after subscript/component selectors).  Returns ``j`` if not an LHS.
        """
        if raw_up in _FIXED_TYPE_DECL_KEYWORDS and (
                _at_statement_start(self.tokens, len(self.tokens))
                or (self.tokens and self.tokens[-1].kind is TokenKind.KEYWORD
                    and self.tokens[-1].value == "DOUBLE")):
            return j
        n = len(text)
        name_end = j
        q = j
        while q < n:
            while q < n and text[q] in (" ", "\t"):
                q += 1
            if q >= n:
                break
            m2 = _IDENT_RE.match(text, q)
            if m2 is None:
                break
            name_end = m2.end()
            q = name_end
        if name_end == j:
            return j
        eq_end = self._find_lhs_assign_eq_end(text, name_end)
        if eq_end < 0:
            return j
        if raw_up == "DO" and (
                self._has_fixed_continuation or self._has_top_level_comma(text, eq_end)):
            return j
        return name_end

    @staticmethod
    def _find_lhs_assign_eq_end(text: str, pos: int) -> int:
        """Return index after ``=`` / ``=>`` if *text[pos:]* is an assignment LHS tail, else -1."""
        n = len(text)
        q = pos
        while q < n:
            while q < n and text[q] in (" ", "\t"):
                q += 1
            if q >= n:
                return -1
            ch = text[q]
            if ch == "(":
                depth = 1
                q += 1
                quote = ""
                while q < n and depth > 0:
                    c = text[q]
                    if quote:
                        if c == quote:
                            if q + 1 < n and text[q + 1] == quote:
                                q += 2
                                continue
                            quote = ""
                    elif c in ("'", '"'):
                        quote = c
                    elif c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                    q += 1
                if depth != 0:
                    return -1
                continue
            if ch in ("%", "."):
                is_dot = ch == "."
                q += 1
                has_seg = False
                while q < n:
                    while q < n and text[q] in (" ", "\t"):
                        q += 1
                    if q >= n:
                        break
                    m = _IDENT_RE.match(text, q)
                    if m is None:
                        break
                    has_seg = True
                    q = m.end()
                if not has_seg:
                    return -1
                if is_dot and q < n and text[q] == ".":
                    return -1
                continue
            if ch == "=":
                if q + 1 < n and text[q + 1] == "=":
                    return -1
                if q + 1 < n and text[q + 1] == ">":
                    return q + 2
                return q + 1
            return -1
        return -1

    @staticmethod
    def _has_top_level_comma(text: str, pos: int) -> bool:
        """True if *text[pos:]* has a comma at paren depth 0 before ``;`` or EOL."""
        n = len(text)
        q = pos
        depth = 0
        quote = ""
        while q < n:
            c = text[q]
            if quote:
                if c == quote:
                    if q + 1 < n and text[q + 1] == quote:
                        q += 2
                        continue
                    quote = ""
            elif c in ("'", '"'):
                quote = c
            elif c == "(":
                depth += 1
            elif c == ")":
                if depth > 0:
                    depth -= 1
            elif depth == 0:
                if c == ",":
                    return True
                if c == ";":
                    return False
            q += 1
        return False

    def _extend_identifier_merge(self, text: str, i: int, j: int) -> Tuple[int, int]:
        """Extend *j* across internal spaces when the next segment is a
        keyword or digit suffix (e.g. "GOTO 10" → GOTO10, "END IF" → ENDIF).

        Fixed-form Fortran ignores blanks inside tokens, so a keyword may be
        split across space-separated segments ("GOT O" ≡ "GOTO").  Once the
        accumulated word forms a keyword, a following digit is NOT merged —
        it is a separate label/number token ("GOT O 340" → GOTO + 340).

        Two bare IDENTIFIERs separated by whitespace stay separate tokens.
        The initial word is tracked to detect soft-keyword + keyword merges
        that produce invalid compounds ("case default" → "casedefault").

        The whole run is tried as one keyword first: stepwise merging would
        otherwise stop at an intermediate sub-keyword ("C O N T I N U E"
        would lex as "C O N T" + "IN" + "U E" because "I N" is itself the
        keyword IN).
        """
        _initial_j = j
        n = len(text)
        k = j
        while k < n and (text[k] == ' ' or text[k] == '\t'):
            k += 1
        if k >= n or not (text[k].isalnum() or text[k] == "_"):
            return j, _initial_j
        run_end, full_upper = self._full_run_keyword(text, i, j)
        if full_upper:
            return run_end, _initial_j
        while True:
            k = j
            while k < len(text) and text[k] in ' \t':
                k += 1
            if k >= len(text):
                break
            if text[k].isalnum() or text[k] == "_":
                j2 = k
                while j2 < len(text) \
                        and (text[j2].isalnum() or text[j2] == "_"):
                    j2 += 1
                next_word = text[k:j2]
                merged_so_far = text[i:j].replace(' ', '').replace('\t', '').upper()
                if (merged_so_far + next_word.upper()) in FORTRAN_KEYWORDS:
                    # The blanks sit INSIDE one keyword ("END IF" ≡ ENDIF,
                    # "DOUBLE PRECISION" ≡ DOUBLEPRECISION, "GOT O" ≡ GOTO).
                    j = j2
                elif self.free_format and next_word.upper() in FORTRAN_KEYWORDS:
                    # A keyword that follows a name is a SEPARATE token, not a
                    # suffix of it: the two are distinct tokens in the source
                    # and the statement needs them apart.  Merging on "the
                    # next word is a keyword" alone joined
                    # ``rank default`` into the single identifier
                    # ``rankdefault``, so the SELECT RANK default branch was
                    # never opened and its body was parsed as part of the
                    # preceding branch (measured: gap_dg_PR100094, whose
                    # ``rank default / stop 4`` executed on the rank(1) path).
                    break
                elif next_word.isdigit():
                    # A digit suffix joins an identifier ("CNT 1" → CNT1),
                    # but never a keyword ("GOT O 340" → GOTO + 340).
                    if merged_so_far in FORTRAN_KEYWORDS:
                        break
                    j = j2
                elif (merged_so_far + next_word).upper() in FORTRAN_KEYWORDS:
                    # Keyword split across blanks: "GOT O" ≡ GOTO
                    j = j2
                elif not self.free_format:
                    up_word = next_word.upper()
                    if (
                        merged_so_far not in FORTRAN_KEYWORDS
                        and merged_so_far not in SOFT_KEYWORDS
                        and merged_so_far not in _FIXED_NONMERGE_WORDS
                        and up_word not in SOFT_KEYWORDS
                        and up_word not in _FIXED_NONMERGE_WORDS
                    ):
                        # Fixed-form blanks inside user identifiers:
                        # "L15 L8" ≡ L15L8, "ALPHA S" ≡ ALPHAS, "T SUB 0" ≡ TSUB0.
                        j = j2
                    else:
                        break
                else:
                    break
            else:
                break
        return j, _initial_j

    def _full_run_keyword(self, text: str, i: int, j: int) -> Tuple[int, str]:
        """Whole-run keyword join for fixed-form blank-insensitive tokens.

        Returns ``(end, keyword)`` when the blank-stripped join of the
        initial word and every following pure-alphabetic segment spells a
        Fortran keyword — e.g. ``C O N T I N U E`` → ("CONTINUE", end after
        'E').  A trailing non-alphabetic segment (digits, e.g. ``GOT O 340``)
        is left as a separate token, so the returned end stops at the last
        alphabetic segment.  Returns ``(j, '')`` when no whole-run keyword
        exists, leaving the caller's stepwise merge to handle the run.
        """
        k = j
        chars = [text[i:j]]
        last_alpha_end = j
        while k < len(text):
            while k < len(text) and text[k] in ' \t':
                k += 1
            if k >= len(text):
                break
            if not (text[k].isalnum() or text[k] == "_"):
                break
            k2 = k
            while k2 < len(text) and (text[k2].isalnum() or text[k2] == "_"):
                k2 += 1
            seg = text[k:k2]
            if not seg.isalpha():
                break
            chars.append(seg)
            last_alpha_end = k2
            k = k2
        joined = ''.join(chars).upper()
        if joined in FORTRAN_KEYWORDS:
            return last_alpha_end, joined
        return j, ''

    def _finalize_identifier_word(self, text: str, i: int, j: int, _initial_j: int) -> Tuple[str, str, int]:
        """Strip internal spaces and roll back invalid soft-keyword merges."""
        word = text[i:j].replace(' ', '')
        upper = word.upper()
        if upper not in FORTRAN_KEYWORDS and _initial_j > i:
            _initial_word = text[i:_initial_j].upper()
            if _initial_word in SOFT_KEYWORDS:
                j = _initial_j
                word = text[i:j]
                upper = word.upper()
        return word, upper, j

    def _emit_keyword_split(self, upper: str, word: str, line: int, col: int, i: int, j: int) -> int:
        """Split a fixed-form DO label from an identifier.

        The only lexical split in Fortran is a DO statement written
        without spaces (``DO150I = 1, 10`` → DO + 150 + I): the digits
        after DO are the statement label and are extracted as an
        INTEGER_LIT, and any remaining identifier is reprocessed.
        Returns the new index, or -1 when no split applies.
        """
        split_pos = self._find_keyword_split(upper)
        if not split_pos:
            return -1
        kw_part = upper[:split_pos]
        id_part = word[split_pos:]
        self.tokens.append(Token(
            TokenKind.KEYWORD, kw_part, line, col, self.source_file))
        if id_part and id_part[0].isdigit():
            k = 0
            while k < len(id_part) and id_part[k].isdigit():
                k += 1
            label_part = id_part[:k]
            rest_part = id_part[k:]
            self.tokens.append(Token(
                TokenKind.INTEGER_LIT, label_part, line, col + split_pos,
                self.source_file))
            if rest_part:
                return j - len(rest_part)
            return j
        self.tokens.append(Token(
            TokenKind.IDENTIFIER, id_part, line, col + split_pos,
            self.source_file))
        return j

    def _lex_radix_literal(self, text: str, i: int, line: int, col: int, prefix_chars: Tuple[str, ...], kind: TokenKind) -> Optional[int]:
        """Lex a radix literal like ``Z'FF'`` / ``O'77'`` / ``B'101'``.

        Returns the new index after the literal, or None when *text[i]* is not
        one of *prefix_chars* or is not followed by a quoted radix value.
        """
        c = text[i]
        if c.upper() not in prefix_chars:
            return None
        if i + 1 >= len(text) or text[i + 1] not in "'\"":
            return None
        quote = text[i + 1]
        j = i + 2
        while j < len(text) and text[j] != quote:
            j += 1
        if j >= len(text):
            return None
        val = text[i:j + 1]
        self.tokens.append(Token(kind, val, line, col, self.source_file))
        return j + 1

    def _lex_dotted_operator(self, text: str, i: int, line: int, col: int) -> Optional[int]:
        """Lex a dotted operator (``.EQ.`` / ``.AND.`` / ``.TRUE.`` / ``.myop.``).

        Returns the new index after the operator, or ``None`` when *text[i]* is
        not a dot.  A dot that is neither an intrinsic nor a delimited defined
        operator is emitted as a standalone DELIMITER: the DEC
        structure-component separator / range separator the source may mean.
        The vocabulary and the delimiting rule are documented at
        ``INTRINSIC_DOTTED_OPERATORS``.
        """
        c = text[i]
        if c != ".":
            return None
        # Canonical form: .WORD. (no blanks inside the name).  The name is
        # taken whatever it is — an intrinsic one is canonicalized onto its
        # spelling, and any OTHER name is a DEFINED operator when the run is
        # delimited.  A defined operator is emitted as ONE OPERATOR token
        # spelled the way an interface declares it (``OPERATOR(.myop.)``), so
        # the expression parser sees an operator reference and not the member
        # chain the dotted name would otherwise spell.
        #
        # The name is LETTERS only — F2018 R1023 ``. letter [letter]... .``.
        # An underscore does not extend it, so ``.my_op.`` is NOT an operator:
        # the run stops at the ``_``, no closing dot follows, and the dots fall
        # through to the DELIMITER branch below (the DEC chain, which the
        # assembly then rejects loudly).  Accepting the underscore here made
        # the lexer emit an OPERATOR token that ``is_defined_operator`` — the
        # letters-only predicate the parser asks — refuses to recognize, and
        # the two authorities disagreeing is how ``r = x .my_op. y`` came out
        # as a bare ``r = x;`` with the operand silently dropped.
        if i + 1 < len(text) and text[i + 1].isalpha():
            j = i + 1
            while j < len(text) and text[j].isalpha():
                j += 1
            if j < len(text) and text[j] == ".":
                word = text[i + 1:j].upper()
                known = _DOTTED_OPERATOR_BY_NAME.get(word)
                if known is not None:
                    # ``.TRUE.``/``.FALSE.`` are LITERALS, not operators, and
                    # R1022 makes the ``_ kind-param`` suffix part of the
                    # literal (``logical-literal-constant is .TRUE. [ _ kind-
                    # param ]``).  Stopping at the closing dot left the
                    # suffix behind as a stray IDENTIFIER, so ``and(.TRUE._1,
                    # ...)`` was rejected with "Expected DELIMITER, got
                    # IDENTIFIER '_1'".  The suffix is consumed the same way a
                    # numeric literal's is, and for the same reason: the
                    # token's spelling is the one authority the parser reads
                    # the kind from.
                    end = j + 1
                    spelling = known
                    if known in (".TRUE.", ".FALSE."):
                        end = self._lex_number_kind(text, i, end)
                        # Canonical literal + the source's own suffix, so the
                        # no-suffix spelling stays exactly what it was.
                        spelling = known + text[j + 1:end]
                    self.tokens.append(Token(TokenKind.OPERATOR,
                                             spelling, line, col, self.source_file))
                    return end
                if _is_delimited_operator_name(text, i, j):
                    self.tokens.append(Token(TokenKind.OPERATOR, f".{word}.",
                                             line, col, self.source_file))
                    return j + 1
        # Try space-separated form: . WORD . (with internal spaces).  This is
        # the intrinsic spelling only — a defined operator is recognized by the
        # blanks AROUND it (above), so padding its name would add a second rule
        # for no source that writes one.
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
            if _look < len(text) and text[_look] == '.' and _word in _DOTTED_OPERATOR_BY_NAME:
                self.tokens.append(Token(TokenKind.OPERATOR, _DOTTED_OPERATOR_BY_NAME[_word],
                                          line, col, self.source_file))
                return _look + 1
        # Otherwise it might be a dot for DEC STRUCTURE member access (pt.x)
        # or a range separator. Emit as a standalone delimiter.
        self.tokens.append(Token(TokenKind.DELIMITER, ".", line, col, self.source_file))
        return i + 1

    def _lex_operator(self, text: str, i: int, line: int, col: int) -> Optional[int]:
        """Lex operators (** // == /= <= >=) and (/ /) array-constructor delimiters."""
        c = text[i]
        # Array constructor start: (/
        #
        # ``(/`` is not a Fortran token (R469 spells the constructor
        # ``( ac-value-list /)`` — two delimiters), it is a lexer
        # convenience.  That convenience must never swallow the first ``/``
        # of a ``//`` concatenation: ``(//)`` is ``(`` ``//`` ``)``, the
        # spelling of a defined-operator generic spec
        # (``INTERFACE OPERATOR(//)``, ``PUBLIC :: OPERATOR(//)``) and of a
        # concatenation parenthesised as ``(//)``.  The same holds for
        # ``(/=)``, the generic spec of the defined operator ``/=``
        # (``INTERFACE OPERATOR(/=)``): swallowing the ``/`` there emitted
        # ``(/`` ``=`` and named the generic ``operator``, so the operator
        # was never resolved.  An array constructor can never begin with
        # ``/`` — there is no unary divide — so a ``/`` immediately after
        # ``(/`` proves this is not one.
        # ``(/)`` is the same parenthesised spelling of the defined operator
        # ``/`` (``INTERFACE OPERATOR(/)``, ``PUBLIC :: OPERATOR(/)``): an
        # ac-value-list cannot be EMPTY, so a ``)`` right after the ``/``
        # proves this is not a constructor either.  Both conveniences must
        # stand aside for it — the OPEN one here and the CLOSE one below —
        # or the spec lexed as ``(/`` ``)`` (or ``(`` ``/)``), the generic
        # was named ``operator`` and every ``/`` reference stayed unresolved
        # (measured: gap_dg_elemental_scalar_args_1).
        if c == "(" and i + 1 < len(text) and text[i + 1] == "/" \
                and not (i + 2 < len(text)
                         and text[i + 2] in "//=)"):
            self.tokens.append(Token(TokenKind.DELIMITER, "(/", line, col, self.source_file))
            return i + 2
        # Array constructor end: /)
        #
        # A ``/)`` immediately preceded by the ``(`` is the operator spec
        # ``(/)``, never the close of a constructor (an empty ac-value-list
        # is not Fortran), so the convenience stands aside there too.
        if c == "/" and i + 1 < len(text) and text[i + 1] == ")" \
                and not (i > 0 and text[i - 1] == "("):
            self.tokens.append(Token(TokenKind.DELIMITER, "/)", line, col, self.source_file))
            return i + 2
        if c not in "+-*/=<>":
            return None
        if c == "*" and i + 1 < len(text) and text[i + 1] == "*":  # **
            self.tokens.append(Token(TokenKind.OPERATOR, "**", line, col, self.source_file))
            return i + 2
        if c == "/" and i + 1 < len(text) and text[i + 1] == "/":  # //
            self.tokens.append(Token(TokenKind.OPERATOR, "//", line, col, self.source_file))
            return i + 2
        if c == "/" and i + 1 < len(text) and text[i + 1] == "=":  # /=
            self.tokens.append(Token(TokenKind.OPERATOR, "/=", line, col, self.source_file))
            return i + 2
        if c == "<" and i + 1 < len(text) and text[i + 1] == "=":  # <=
            self.tokens.append(Token(TokenKind.OPERATOR, "<=", line, col, self.source_file))
            return i + 2
        if c == ">" and i + 1 < len(text) and text[i + 1] == "=":  # >=
            self.tokens.append(Token(TokenKind.OPERATOR, ">=", line, col, self.source_file))
            return i + 2
        if c == "=" and i + 1 < len(text) and text[i + 1] == "=":  # ==
            self.tokens.append(Token(TokenKind.OPERATOR, "==", line, col, self.source_file))
            return i + 2
        self.tokens.append(Token(TokenKind.OPERATOR, c, line, col, self.source_file))
        return i + 1

    def _lex_delimiter(self, text: str, i: int, line: int, col: int) -> int:
        """Lex a delimiter or unknown character; returns the new index."""
        c = text[i]
        self.tokens.append(Token(TokenKind.DELIMITER, c, line, col, self.source_file))
        return i + 1

    def _tokenize_line(self, text: str, start_col: int = 1) -> None:
        """Tokenize a single line of Fortran code."""
        text = text.lstrip()
        if not text:
            return
        i = 0
        n = len(text)
        line = self.line
        base_col = start_col
        tokens_append = self.tokens.append
        sf = self.source_file
        tok_cls = Token
        tk_delim = TokenKind.DELIMITER
        while i < n:
            c = text[i]
            if c == " " or c == "\t":
                i += 1
                while i < n and (text[i] == " " or text[i] == "\t"):
                    i += 1
                continue
            if c.isspace():
                i += 1
                continue
            col = base_col + i
            if c in "),;:":
                tokens_append(tok_cls(tk_delim, c, line, col, sf))
                i += 1
                continue
            if c == "(" and (i + 1 >= n or text[i + 1] != "/"):
                tokens_append(tok_cls(tk_delim, "(", line, col, sf))
                i += 1
                continue
            # String literals
            if c in "'\"":
                i = self._lex_string_literal(text, i, line, col)
                continue
            # Hollerith constants: <count>H<chars> and plain integers
            if c.isdigit():
                m_int = _INT_FAST_RE.match(text, i)
                j_int = m_int.end() if m_int is not None else i + 1
                if j_int >= n or text[j_int] not in ".eEdDhH_ \t":
                    tokens_append(tok_cls(TokenKind.INTEGER_LIT, text[i:j_int], line, col, sf))
                    i = j_int
                    continue
                _hol_i = self._lex_hollerith(text, i, line, col)
                if _hol_i is not None:
                    i = _hol_i
                    continue
            if c in "zZxXoObB" and i + 1 < n and text[i + 1] in "'\"":
                radix = self._lex_radix_literal(text, i, line, col, ("Z", "X"), TokenKind.HEX_LIT)
                if radix is None:
                    radix = self._lex_radix_literal(text, i, line, col, ("O",), TokenKind.OCTAL_LIT)
                if radix is None:
                    radix = self._lex_radix_literal(text, i, line, col, ("B",), TokenKind.BINARY_LIT)
                if radix is not None:
                    i = radix
                    continue
            # Numbers (integer, real, double)
            if c.isdigit() or (c == "." and i + 1 < n and text[i + 1].isdigit()):
                tok, end_pos = self._lex_number(text, i, line, col)
                tokens_append(tok)
                i = end_pos
                continue
            # Identifiers and keywords
            if c.isalpha() or c == "_":
                i = self._lex_identifier(text, i, line, col)
                continue
            if c == ".":
                dotted = self._lex_dotted_operator(text, i, line, col)
                if dotted is not None:
                    i = dotted
                    continue
            if c == "+" or c == "-":
                tokens_append(tok_cls(TokenKind.OPERATOR, c, line, col, sf))
                i += 1
                continue
            if c in "=<>" and (i + 1 >= n or text[i + 1] != "="):
                tokens_append(tok_cls(TokenKind.OPERATOR, c, line, col, sf))
                i += 1
                continue
            if c == "*" and (i + 1 >= n or text[i + 1] != "*"):
                tokens_append(tok_cls(TokenKind.OPERATOR, "*", line, col, sf))
                i += 1
                continue
            op = self._lex_operator(text, i, line, col)
            if op is not None:
                i = op
                continue
            i = self._lex_delimiter(text, i, line, col)
    @staticmethod
    def _find_keyword_split(upper: str) -> int:
        """Find a fixed-format DO-label split point, or 0.

        A run of alphanumerics is ONE token in Fortran — the language has
        no reserved words, so ``INTEGERS``, ``DIMENSIONNUMS``, ``CYCLES``
        are single identifiers, never a keyword prefix plus a suffix
        (verified against gfortran: single-line ``INTEGERS`` / ``DIMENSIONNUMS``
        lex as one name).  The only legitimate lexical split is the
        fixed-form DO-loop written without spaces (``DO150I = 1, 10``), where
        the digits are the statement label.  Keyword-vs-identifier
        disambiguation for statement keywords (e.g. a continued
        ``DIMENSION`` + ``NUMS(2)`` rejoined by the fixed-format
        preprocessor) is a parser-level concern — see the bare-reference
        backtrace in ``_parse_statement_inner``.

        Returns the split position (length of keyword), or 0 if no split
        found.
        """
        if len(upper) > 2 and upper.startswith("DO") and upper[2].isdigit():
            return 2  # split as DO + label digits
        return 0

    def _lex_number(self, text: str, start: int, line: int, col: int) -> tuple[Token, int]:
        """Lex a numeric literal (integer, real, double precision).
        Returns (token, end_pos) where end_pos is the index after the last consumed char.
        Whitespace within numeric literals is skipped (valid Fortran, e.g. "0. 0D0")."""
        i, has_dot = self._scan_number_prefix(text, start)
        # A real constant that already contains a decimal point may carry
        # embedded blanks, including before the E/D exponent (legacy Fortran,
        # e.g. "3.1415 92653 D0").  A pure integer constant must NOT skip
        # blanks before E/D: that would swallow an adjacent identifier
        # (e.g. "CHARACTER*8 E1" → E1 must stay a separate token).
        i, end_pos, has_d, has_exp = self._lex_number_exponent(text, i, False, allow_ws=has_dot)
        end_pos = self._lex_number_kind(text, i, end_pos)

        val = ''.join(c for c in text[start:end_pos] if not c.isspace())

        if has_d:
            return Token(TokenKind.DOUBLE_LIT, val, line, col, self.source_file), end_pos
        elif has_dot or has_exp:
            return Token(TokenKind.REAL_LIT, val, line, col, self.source_file), end_pos
        else:
            return Token(TokenKind.INTEGER_LIT, val, line, col, self.source_file), end_pos

    def _scan_number_prefix(self, text: str, start: int) -> Tuple[int, bool]:
        """Scan the leading digits/dot of a numeric literal; returns (i, has_dot)."""
        i = start
        has_dot = False
        while i < len(text):
            if text[i].isspace():
                saved = i
                i = self._skip_ws(text, i)
                if i >= len(text):
                    break
                nc = text[i]
                if nc.isdigit() or nc == '.' or nc in '+-':
                    continue  # whitespace between parts of the number
                i = saved
                break
            if text[i].isdigit():
                i += 1
                continue
            if text[i] == ".":
                if has_dot:
                    break
                nxt = self._skip_ws(text, i + 1)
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
        return i, has_dot

    @staticmethod
    def _skip_ws(text: str, pos: int) -> int:
        """Skip whitespace in *text* from *pos*."""
        while pos < len(text) and text[pos] in ' \t':
            pos += 1
        return pos

    def _lex_number_exponent(self, text: str, i: int, has_d: bool, allow_ws: bool = False) -> Tuple[int, int, bool, bool]:
        """Consume an E/D exponent suffix; returns (i, end, has_d, has_exp).

        For real constants that already contain a decimal point, blanks
        before the E/D exponent are ignored (legacy Fortran: "3.1415 92653
        D0" is one DOUBLE PRECISION literal).  For pure integer constants,
        whitespace before E/D is NOT skipped so that an adjacent identifier
        stays a separate token (e.g. CHARACTER*8 E1 → *8 + E1, not 8E1).
        """
        end_pos = i
        has_exp = False
        j = self._skip_ws(text, i) if allow_ws else i
        if j < len(text) and text[j].upper() in "ED":
            k = j + 1
            if k < len(text) and text[k] in "+-":
                k += 1
            if k < len(text) and text[k].isdigit():
                if text[j].upper() == "D":
                    has_d = True
                has_exp = True
                i = k
                while i < len(text) and text[i].isdigit():
                    i += 1
                end_pos = i
        return i, end_pos, has_d, has_exp

    def _lex_number_kind(self, text: str, i: int, end_pos: int) -> int:
        """Consume a ``_kind`` suffix; returns the new end_pos.

        R1024 makes ``kind-param`` a digit-string OR a ``scalar-int-constant-
        name``, and a name's letters, digits and underscores are all part of
        it — ``0.0_c_double`` (iso_c_binding) and ``1.0_r8_`` (a user's own
        ``r8_``) are one literal each.  Stopping the run at the first ``_``
        split them after the first segment, and the parser then met the rest
        as a stray IDENTIFIER (``Expected DELIMITER, got IDENTIFIER
        '_double'``), rejecting a whole file of valid code
        (c_kind_tests_3 / transfer_simplify_3).  The run therefore continues
        over ``_`` once it has a first character to attach it to, and the
        suffix is consumed by the SAME identifier rule a name is.
        """
        kind_pos = end_pos
        while kind_pos < len(text) and text[kind_pos] in ' \t':
            kind_pos += 1
        if kind_pos >= len(text) or text[kind_pos] != "_":
            return end_pos
        j = kind_pos + 1
        while j < len(text) and (text[j].isalnum() or text[j] == "_"):
            j += 1
        return j

# ── Convenience function ───────────────────────────────────────────

def tokenize(source: str, source_file: str = "", free_format: bool = False) -> List[Token]:
    """Tokenize Fortran source code."""
    lexer = FortranLexer(source, source_file, free_format)
    return lexer.tokenize()
