"""A cpp directive in a FIXED-format file must survive as its own line.

``_join_fixed_format`` walks every physical line and applies the fixed-form
column rules: a non-blank column 6 marks a CONTINUATION, so the first six
columns are dropped and the rest is appended to the previous logical line.

A cpp directive such as ``#if defined(_OPENMP)`` is not a Fortran statement
and is not subject to those rules — the C preprocessor sees it BEFORE
fixed-form layout is interpreted at all.  But the walk never checked for one,
so ``#if defined(_OPENMP)`` had column 6 = ``f`` (non-blank), was read as a
continuation, lost its first six characters, and was glued onto the previous
line as ``fined(_OPENMP)``.

That is what broke the LAPACK ``*chkee`` files.  ``dchkee.F`` has::

    PROGRAM DCHKEE
    #if defined(_OPENMP)
          use omp_lib
    #endif
    INTEGER NMAX
    ...

The ``#if`` line joined into the PROGRAM line as ``PROGRAM DCHKEE fined(...)``,
which is not a valid PROGRAM statement, so the whole unit degraded to the
parser's ``implied_program`` and EVERY declaration in it was lost —
``error[H007]: unit 'implied_program' references variable 'nout' which
resolves to no symbol``.  Eight files (c/d/s/z chkee, plus their _64
variants) failed conversion for this one reason.

``_DCHKEE_HEAD`` below is a minimal reproduction of that defect: the head of
the corpus file verbatim, in genuine fixed-form columns (``#`` in column 1,
the statement field from column 7, ``$`` in column 6 for a real continuation).
Preprocessing it reproduces the corpus file's own preprocessed output for that
region line for line (its first 20 lines — the directive stands alone and the
``PROGRAM`` statement it follows is not modified), so the test pins the same
defect without reading the benchmark tree.

These tests judge the DIRECTIVE LINE itself (the root), not the downstream
symptom, so they fail on the real defect rather than on a proxy.
"""

from src.steps.step2_preproc import (
    preprocess_file,
    _join_fixed_format,
)

# The head of LAPACK's ``TESTING/EIG/dchkee.F`` (its lines 1039-1075), kept
# verbatim: the PROGRAM statement, the ``#if defined(_OPENMP)`` block, the
# PARAMETER declarations, and a ``$``-continued LOGICAL declaration.  Trailing
# blanks are significant — they are part of the fixed-form columns.
_DCHKEE_HEAD = "\n".join([
    "      PROGRAM DCHKEE      ",
    "*",
    "#if defined(_OPENMP)",
    "      use omp_lib",
    "#endif",
    "*",
    "*  -- LAPACK test routine --",
    "*  -- LAPACK is a software package provided by Univ. of Tennessee,    --",
    "*  -- Univ. of California Berkeley, Univ. of Colorado Denver and NAG Ltd..--",
    "*",
    "*  =====================================================================",
    "*",
    "*     .. Parameters ..",
    "      INTEGER            NMAX",
    "      PARAMETER          ( NMAX = 132 )",
    "      INTEGER            NCMAX",
    "      PARAMETER          ( NCMAX = 20 )",
    "      INTEGER            NEED",
    "      PARAMETER          ( NEED = 14 )",
    "      INTEGER            LWORK",
    "      PARAMETER          ( LWORK = NMAX*( 5*NMAX+5 )+1 )",
    "      INTEGER            LIWORK",
    "      PARAMETER          ( LIWORK = NMAX*( 5*NMAX+20 ) )",
    "      INTEGER            MAXIN",
    "      PARAMETER          ( MAXIN = 20 )",
    "      INTEGER            MAXT",
    "      PARAMETER          ( MAXT = 30 )",
    "      INTEGER            NIN, NOUT",
    "      PARAMETER          ( NIN = 5, NOUT = 6 )",
    "*     ..",
    "*     .. Local Scalars ..",
    "      LOGICAL            CSD, DBB, DGG, DSB, FATAL, GLM, GQR, GSV, LSE,",
    "     $                   NEP, DBK, DBL, SEP, DES, DEV, DGK, DGL, DGS,",
    "     $                   DGV, DGX, DSX, SVD, DVX, DXV, TSTCHK, TSTDIF,",
    "     $                   TSTDRV, TSTERR",
    "      CHARACTER          C1",
    "      CHARACTER*3        C3, PATH",
]) + "\n"


class TestCppDirectiveInFixedFormat:
    """A directive line is opaque: not truncated, not joined, not a break."""

    def test_if_directive_is_not_joined_into_the_previous_line(self):
        """The ``#if`` line keeps its own columns; nothing is glued on."""
        lines = [
            "      PROGRAM DCHKEE      ",
            "#if defined(_OPENMP)",
            "      use omp_lib",
            "#endif",
            "      INTEGER N",
        ]
        out = _join_fixed_format(lines, fc="gfortran")
        stripped = [ln.rstrip("\n") for ln in out]
        # Exact line equality, not substring: ``"#if defined(_OPENMP)"``
        # itself contains ``"fined(_OPENMP)"`` (as ``de`` + ``fined(``), so a
        # substring test on the joined text cannot tell the corruption from
        # the intact directive.
        assert "      PROGRAM DCHKEE      " in stripped, (
            "the PROGRAM line was modified: " + repr(out))
        assert "#if defined(_OPENMP)" in stripped, (
            "the directive is not intact: " + repr(out))

    def test_directives_survive_verbatim(self):
        """Each directive is emitted as its own line, unmodified."""
        lines = [
            "      PROGRAM P",
            "#if defined(_OPENMP)",
            "      use omp_lib",
            "#endif",
            "      INTEGER N",
        ]
        out = _join_fixed_format(lines, fc="gfortran")
        stripped_lines = [ln.rstrip("\n") for ln in out]
        assert "#if defined(_OPENMP)" in stripped_lines
        assert "#endif" in stripped_lines

    def test_directive_is_not_truncated_at_column_72(self):
        """A long ``#if`` exceeds column 72 and must not be cut."""
        cond = ("#if defined(AAA) && defined(BBB) && defined(CCC) && "
                "defined(DDD) && defined(EEE) && defined(FFF)")
        assert len(cond) > 72
        out = _join_fixed_format(["      PROGRAM P", cond], fc="gfortran")
        assert cond in [ln.rstrip("\n") for ln in out], \
            "a directive was truncated at column 72"

    def test_directive_does_not_absorb_the_next_line(self):
        """A directive is opaque: the line after it is NOT appended to it.

        The directive keeps its own logical line.  Joining anything onto it
        (or onto the line before it through it) would corrupt both, and once
        two Fortran fragments are merged the later ``#if``/``#endif`` can no
        longer select between them — the merge is lossy across a conditional
        boundary, so the boundary must terminate the chain.  The corpus has
        no continuation chain spanning a directive (checked over LAPACK's
        fixed-form tree), so this is the conservative choice for a pattern
        that does not occur.
        """
        lines = [
            "      X = 1",
            "#if defined(FOO)",
            "     $    2",
            "#endif",
        ]
        out = _join_fixed_format(lines, fc="gfortran")
        assert "#if defined(FOO)" in [ln.rstrip("\n") for ln in out]
        assert "#endif" in [ln.rstrip("\n") for ln in out]
        # Nothing from the following physical line may land on the directive.
        for ln in out:
            if ln.startswith("#if"):
                assert ln.strip() == "#if defined(FOO)", (
                    "a following line was appended to the directive: "
                    + repr(out))
        # And the directive must not land on the preceding statement either.
        for ln in out:
            if ln.lstrip().startswith("X = 1"):
                assert "#" not in ln, (
                    "the directive was appended to the statement: "
                    + repr(out))


class TestFixedFormatFileRegression:
    """The fixed-form file that exposed this must preprocess to valid Fortran.

    ``_DCHKEE_HEAD`` is the corpus file's own head, so the run below exercises
    the whole preprocess step (format detection, tab/column-72 normalization,
    continuation joining, cpp conditional evaluation) on the construct that
    used to break — not the join helper alone.
    """

    def test_program_statement_survives_preprocessing(self, tmp_path):
        src = tmp_path / "dchkee_head.f"
        src.write_text(_DCHKEE_HEAD, encoding="utf-8")
        lines = preprocess_file(str(src))["preprocessed_text"].split("\n")
        # The PROGRAM statement must be a line of its own — exact match, so
        # an appended fragment of any spelling is caught (a substring test
        # cannot be used: the intact directive contains "fined(" itself).
        prog = [ln for ln in lines if "PROGRAM DCHKEE" in ln.upper()]
        assert prog, "PROGRAM DCHKEE disappeared from the preprocessed text"
        for ln in prog:
            assert ln.strip() == "PROGRAM DCHKEE", (
                "the PROGRAM statement carries extra text: " + repr(ln))
