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

These tests judge the DIRECTIVE LINE itself (the root), not the downstream
symptom, so they fail on the real defect rather than on a proxy.
"""

import os

import pytest

from src.steps.step2_preproc import (
    preprocess_file,
    _join_fixed_format,
)

# The real corpus file, if the benchmark tree is present.  The regression it
# pins is the reason this test exists; a unit test on a synthetic snippet
# could pass while the corpus file still broke.
_DCHKEE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "benchmarks", "lapack", "TESTING", "EIG", "dchkee.F")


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


class TestDchkeeRegression:
    """The corpus file that exposed this must preprocess to valid Fortran."""

    @pytest.mark.skipif(not os.path.exists(_DCHKEE),
                        reason="LAPACK benchmark tree not present")
    def test_program_statement_survives_preprocessing(self):
        res = preprocess_file(_DCHKEE)
        lines = res["preprocessed_text"].split("\n")
        # The PROGRAM statement must be a line of its own — exact match, so
        # an appended fragment of any spelling is caught (a substring test
        # cannot be used: the intact directive contains "fined(" itself).
        prog = [ln for ln in lines if "PROGRAM DCHKEE" in ln.upper()]
        assert prog, "PROGRAM DCHKEE disappeared from the preprocessed text"
        for ln in prog:
            assert ln.strip() == "PROGRAM DCHKEE", (
                "the PROGRAM statement carries extra text: " + repr(ln))
