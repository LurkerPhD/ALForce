"""A cpp directive in a FIXED-format file must survive as its own line.

``src.hir.source_normalization._join_fixed_format`` must treat a column-1 ``#``
directive as opaque (never truncated at column 72, never read as a column-6
continuation), and the full Path A pipeline must parse ``PROGRAM DCHKEE`` and
retain its declarations rather than degrading to ``implied_program``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.semantic_values import EntityKind
from alforce.hir.source_normalization import _join_fixed_format
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker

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

    def test_if_directive_is_not_joined_into_the_previous_line(self) -> None:
        lines = [
            "      PROGRAM DCHKEE      ",
            "#if defined(_OPENMP)",
            "      use omp_lib",
            "#endif",
            "      INTEGER N",
        ]
        out = _join_fixed_format(lines, fc="gfortran")
        stripped = [ln.rstrip("\n") for ln in out]
        assert "      PROGRAM DCHKEE      " in stripped, repr(out)
        assert "#if defined(_OPENMP)" in stripped, repr(out)

    def test_directives_survive_verbatim(self) -> None:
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

    def test_directive_is_not_truncated_at_column_72(self) -> None:
        cond = ("#if defined(AAA) && defined(BBB) && defined(CCC) && "
                "defined(DDD) && defined(EEE) && defined(FFF)")
        assert len(cond) > 72
        out = _join_fixed_format(["      PROGRAM P", cond], fc="gfortran")
        assert cond in [ln.rstrip("\n") for ln in out], (
            "a directive was truncated at column 72"
        )

    def test_directive_does_not_absorb_the_next_line(self) -> None:
        lines = [
            "      X = 1",
            "#if defined(FOO)",
            "     $    2",
            "#endif",
        ]
        out = _join_fixed_format(lines, fc="gfortran")
        assert "#if defined(FOO)" in [ln.rstrip("\n") for ln in out]
        assert "#endif" in [ln.rstrip("\n") for ln in out]
        for ln in out:
            if ln.startswith("#if"):
                assert ln.strip() == "#if defined(FOO)", repr(out)
        for ln in out:
            if ln.lstrip().startswith("X = 1"):
                assert "#" not in ln, repr(out)


class TestFixedFormatFileRegression:
    """The fixed-form file that exposed this must parse as DCHKEE and keep its decls."""

    def test_program_statement_survives_preprocessing(self, tmp_path: Path) -> None:
        src = tmp_path / "dchkee_head.f"
        src.write_text(_DCHKEE_HEAD + "      END\n", encoding="utf-8")
        pre = _build_preproc_file_record(
            {"id": "dchkee_head", "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        unit_names = [u.get("name", "").lower() for u in parsed["units"]]
        assert "dchkee" in unit_names, unit_names
        assert "implied_program" not in unit_names, unit_names

        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, res.diagnostics.errors()
        bp = ctx.bound_program
        assert bp is not None
        entity_names = {
            np.emitted_name.lower()
            for ent in bp.entities
            if ent.entity_id.kind is EntityKind.DATA
            for np in bp.names_for(ent.entity_id)
        }
        assert {"nmax", "nout", "csd", "c3", "path"} <= entity_names
