"""Automated P2 Strict-Aliasing Verification Matrix (M1 + M2 + M2-A + H2-Obs).

Covers performance_optimization_plan.md (v1.1) §1 & §3.3:
  - M1: gap_strict_aliasing_type_pun_through_void_ptr.f in 3 build modes
        (same-TU -O3, cross-TU -O3, cross-TU -O3 -flto).
  - M2: COMMON cross-unit reinterpretation, EQUIVALENCE single-side call+return,
        COMPLEX->REAL legacy extension (-fallow-argument-mismatch), Cray pointer
        cross-type write/read.
  - M2-A: cross-unit COMMON + single-side dummy return read, derived-type member
          storage association overlap, non-zero byte offset & differing-width
          partial overlap (REAL*8 vs INTEGER*4(2)), unaligned byte offset safe
          read/write.
  - H2-Obs: observational diagnostic probe for TWO_FN(F, IW) and COM_FN(F)
            logging -O0 vs -O3 without asserting fixed output.

Environment controls:
  - ALFORCE_TEST_STRICT_ALIASING:
      "0" / unset (default): test under -fno-strict-aliasing baseline (passes now).
      "1" / "strict":        test under -fstrict-aliasing (gates P2 once merged).
      "both":                test under BOTH -fno-strict-aliasing and -fstrict-aliasing.
  - ALFORCE_TEST_ALIAS_COMPILERS:
      comma-separated list of C++ compilers (default: "g++,clang++" filtered to installed).
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from alforce.pipeline import cli_main

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = ROOT / "src" / "alforce"
M1_FIXTURE = ROOT / "tests" / "e2e_single" / "gap_strict_aliasing_type_pun_through_void_ptr.f"

LOGGER = logging.getLogger(__name__)


def _aliasing_modes() -> list[str]:
    mode = os.environ.get("ALFORCE_TEST_STRICT_ALIASING", "0").strip().lower()
    if mode in ("1", "true", "yes", "strict"):
        return ["-fstrict-aliasing"]
    if mode == "both":
        return ["-fno-strict-aliasing", "-fstrict-aliasing"]
    return ["-fno-strict-aliasing"]


def _available_compilers() -> list[str]:
    raw = os.environ.get("ALFORCE_TEST_ALIAS_COMPILERS", "g++,clang++")
    found = [c.strip() for c in raw.split(",") if c.strip() and shutil.which(c.strip())]
    return found or ["g++"]


ALIAS_MODES = _aliasing_modes()
CXX_COMPILERS = _available_compilers()


def _run_cmd(cmd: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _compile_and_run_gfortran(
    tmp_path: Path,
    sources: dict[str, str],
    *,
    opt: str = "-O3",
    extra_flags: list[str] | None = None,
    separate_tu: bool = False,
) -> str:
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required for reference verification")

    fdir = tmp_path / f"fort_{opt.lstrip('-')}_{'sep' if separate_tu else 'same'}"
    fdir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for name, text in sources.items():
        p = fdir / name
        p.write_text(text, encoding="utf-8")
        paths.append(p)

    flags = [opt, *(extra_flags or [])]
    exe = fdir / "ref_bin"
    if separate_tu and len(paths) > 1:
        objs: list[str] = []
        for p in paths:
            obj = fdir / f"{p.stem}.o"
            r = _run_cmd([gfortran, *flags, "-c", str(p), "-o", str(obj)], cwd=fdir)
            assert r.returncode == 0, f"gfortran -c failed on {p.name}:\n{r.stderr}"
            objs.append(str(obj))
        r = _run_cmd([gfortran, *flags, *objs, "-o", str(exe)], cwd=fdir)
        assert r.returncode == 0, f"gfortran link failed:\n{r.stderr}"
    else:
        r = _run_cmd([gfortran, *flags, *[str(p) for p in paths], "-o", str(exe)], cwd=fdir)
        assert r.returncode == 0, f"gfortran compile failed:\n{r.stderr}"

    run = _run_cmd([str(exe)], cwd=fdir)
    assert run.returncode == 0, f"gfortran binary failed (rc={run.returncode}):\n{run.stderr}"
    return run.stdout.strip()


def _transpile_sources(tmp_path: Path, sources: dict[str, str]) -> tuple[Path, list[Path]]:
    src_dir = tmp_path / "fsrc"
    out_dir = tmp_path / "cpp_out"
    src_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    paths: list[str] = []
    for name, text in sources.items():
        p = src_dir / name
        p.write_text(text, encoding="utf-8")
        paths.append(str(p))

    old_argv = sys.argv
    try:
        sys.argv = ["alforce", *paths, "-o", str(out_dir), "-q"]
        rc = cli_main()
    finally:
        sys.argv = old_argv
    assert rc == 0, f"alforce transpilation failed for {list(sources.keys())}"

    cpp_files = sorted(out_dir.rglob("*.cpp"))
    assert cpp_files, "alforce emitted no .cpp files"
    return out_dir, cpp_files


def _compile_and_run_cpp(
    tmp_path: Path,
    out_dir: Path,
    cpp_files: list[Path],
    *,
    compiler: str,
    opt: str = "-O3",
    alias_flag: str = "-fno-strict-aliasing",
    separate_tu: bool = False,
    lto: bool = False,
) -> str:
    if shutil.which(compiler) is None:
        pytest.skip(f"{compiler} not available")

    tag = f"{compiler}_{opt.lstrip('-')}_{alias_flag.lstrip('-')}_{'sep' if separate_tu else 'same'}{'_lto' if lto else ''}"
    bdir = tmp_path / f"build_{tag}"
    bdir.mkdir(parents=True, exist_ok=True)

    base_flags = [
        "-std=c++17",
        opt,
        alias_flag,
        "-DF2C_ABI_GFORTRAN",
        "-DF2C_COMPILER_GFORTRAN",
        "-DF2C_FC_GFORTRAN",
        "-DF2C_NO_BLAS",
        "-Wno-narrowing",
        f"-I{RUNTIME_INCLUDE}",
        f"-I{out_dir}",
    ]
    if compiler.startswith("clang"):
        # Work around pre-existing f2c_readability.h:107 emitting
        # __attribute__((common)) under __clang__, which Clang C++ rejects.
        base_flags.append("-DF2C_ATTR_COMMON_BA=__attribute__((weak))")
    if lto:
        base_flags.append("-flto")

    exe = bdir / "cpp_bin"
    if separate_tu and len(cpp_files) > 1:
        objs: list[str] = []
        for idx, cp in enumerate(cpp_files):
            obj = bdir / f"tu_{idx}_{cp.stem}.o"
            r = _run_cmd([compiler, *base_flags, "-c", str(cp), "-o", str(obj)], cwd=bdir)
            assert r.returncode == 0, f"{compiler} -c failed on {cp.name}:\n{r.stderr}"
            objs.append(str(obj))
        link_flags = [opt, alias_flag] + (["-flto"] if lto else [])
        r = _run_cmd([compiler, *link_flags, *objs, "-lm", "-o", str(exe)], cwd=bdir)
        assert r.returncode == 0, f"{compiler} link failed:\n{r.stderr}"
    else:
        r = _run_cmd(
            [compiler, *base_flags, *[str(p) for p in cpp_files], "-lm", "-o", str(exe)],
            cwd=bdir,
        )
        assert r.returncode == 0, f"{compiler} compile failed:\n{r.stderr}"

    run = _run_cmd([str(exe)], cwd=bdir)
    assert run.returncode == 0, f"{compiler} binary failed (rc={run.returncode}):\n{run.stderr}"
    return run.stdout.strip()


def _parse_floats(out: str) -> list[float]:
    return [float(tok) for tok in out.split()]


@pytest.fixture(scope="module")
def _case_cache(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[str, Path, list[Path]]]:
    """Cache (gfortran_ref_out, cpp_out_dir, cpp_files) per unique Fortran test case."""
    return {}


def _prepare_case(
    cache: dict[str, tuple[str, Path, list[Path]]],
    tmp_path_factory: pytest.TempPathFactory,
    key: str,
    sources: dict[str, str],
    *,
    opt: str = "-O3",
    gfortran_extra: list[str] | None = None,
    separate_tu: bool = False,
) -> tuple[str, Path, list[Path]]:
    cached = cache.get(key)
    if cached is not None:
        return cached
    case_dir = tmp_path_factory.mktemp(key)
    fort_out = _compile_and_run_gfortran(
        case_dir, sources, opt=opt, extra_flags=gfortran_extra, separate_tu=separate_tu
    )
    out_dir, cpp_files = _transpile_sources(case_dir, sources)
    result = (fort_out, out_dir, cpp_files)
    cache[key] = result
    return result


def _assert_numeric_exact(got: str, want: str, context: str) -> None:
    got_vals = _parse_floats(got)
    want_vals = _parse_floats(want)
    assert len(got_vals) == len(want_vals) and len(want_vals) > 0, (
        f"{context}: token count mismatch: got={got!r} want={want!r}"
    )
    for i, (g, w) in enumerate(zip(got_vals, want_vals)):
        assert g == pytest.approx(w, rel=0.0, abs=1e-6), (
            f"{context}: value[{i}] mismatch: got={g} want={w} (raw got={got!r}, want={want!r})"
        )


# ═════════════════════════════════════════════════════════════════════════════
# M1: gap_strict_aliasing_type_pun_through_void_ptr.f (same-TU, cross-TU, LTO)
# ═════════════════════════════════════════════════════════════════════════════

M1_SPLIT_MAIN = """\
      PROGRAM GAP_SA_TYPE_PUN
      IMPLICIT NONE
      REAL(4)    :: F(2)
      INTEGER(4) :: IW(2)
      EQUIVALENCE (F, IW)
      F(1) = 1.0
      CALL SET3(IW)
      WRITE(*,'(1X,F20.10)') F(1)
      END PROGRAM
"""

M1_SPLIT_SET3 = """\
      SUBROUTINE SET3(A)
      IMPLICIT NONE
      INTEGER(4) :: A(*)
      A(1) = 1077936128
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
@pytest.mark.parametrize("build_mode", ["same_tu", "cross_tu", "cross_tu_lto"])
def test_m1_gap_strict_aliasing_void_ptr_modes(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
    build_mode: str,
) -> None:
    """M1: gap_strict_aliasing_type_pun_through_void_ptr.f in same-TU, cross-TU, and -flto."""
    if build_mode == "same_tu":
        sources = {"m1_same.f": M1_FIXTURE.read_text(encoding="utf-8")}
        separate = False
        lto = False
        cache_key = "m1_same"
    else:
        sources = {"m1_main.f": M1_SPLIT_MAIN, "m1_set3.f": M1_SPLIT_SET3}
        separate = True
        lto = build_mode == "cross_tu_lto"
        cache_key = "m1_split"

    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, cache_key, sources, separate_tu=separate
    )
    assert fort_out == "3.0000000000", f"unexpected gfortran baseline: {fort_out!r}"
    if separate:
        assert len(cpp_files) == 2, f"expected 2 separate C++ TUs, got {cpp_files}"

    cpp_out = _compile_and_run_cpp(
        tmp_path,
        out_dir,
        cpp_files,
        compiler=compiler,
        opt="-O3",
        alias_flag=alias_flag,
        separate_tu=separate,
        lto=lto,
    )
    assert cpp_out == "3.0000000000", (
        f"M1 [{build_mode}] {compiler} {alias_flag} mismatch: got={cpp_out!r} want='3.0000000000'"
    )


# ═════════════════════════════════════════════════════════════════════════════
# M2: 4 Fortran channel adversarial tests (C1/C2/C3-H2/C4; C5 in tests/runtime/)
# ═════════════════════════════════════════════════════════════════════════════

M2_COMMON_MAIN = """\
      PROGRAM M2_COMMON
      IMPLICIT NONE
      REAL(4) :: F(4)
      COMMON /M2CBLK/ F
      F(1) = 1.0
      F(2) = 2.0
      CALL M2_WR_COMMON()
      WRITE(*,'(1X,2F14.6)') F(1), F(2)
      END PROGRAM
"""

M2_COMMON_WRITER = """\
      SUBROUTINE M2_WR_COMMON()
      IMPLICIT NONE
      INTEGER(4) :: IW(4)
      COMMON /M2CBLK/ IW
      IW(1) = 1077936128
      IW(2) = 1084227584
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
@pytest.mark.parametrize("separate", [False, True], ids=["same_tu", "cross_tu"])
def test_m2_common_cross_unit_reinterpretation(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
    separate: bool,
) -> None:
    """M2-C2: COMMON cross-unit type reinterpretation (REAL*4 <-> INTEGER*4)."""
    if separate:
        sources = {"m2_c_main.f": M2_COMMON_MAIN, "m2_c_wr.f": M2_COMMON_WRITER}
        cache_key = "m2_common_sep"
    else:
        sources = {"m2_c_all.f": M2_COMMON_MAIN + "\n" + M2_COMMON_WRITER}
        cache_key = "m2_common_same"

    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, cache_key, sources, separate_tu=separate
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path,
        out_dir,
        cpp_files,
        compiler=compiler,
        opt="-O3",
        alias_flag=alias_flag,
        separate_tu=separate,
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-COMMON {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [3.0, 5.0]


M2_EQUIV_SRC = """\
      PROGRAM M2_EQUIV
      IMPLICIT NONE
      REAL(4) :: F(4)
      INTEGER(4) :: IW(4)
      INTEGER(4) :: OUT_BITS
      EQUIVALENCE (F, IW)
      F(1) = 1.0
      F(2) = 2.0
      F(3) = 4.0
      CALL M2_WR_INT(IW)
      CALL M2_RD_INT(IW, OUT_BITS)
      WRITE(*,'(1X,2F14.6,1X,I12)') F(1), F(2), OUT_BITS
      END PROGRAM

      SUBROUTINE M2_WR_INT(A)
      IMPLICIT NONE
      INTEGER(4) :: A(*)
      A(1) = 1077936128
      A(2) = 1088421888
      END SUBROUTINE

      SUBROUTINE M2_RD_INT(A, B)
      IMPLICIT NONE
      INTEGER(4) :: A(*), B
      B = A(3)
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2_equivalence_single_side_call_and_return(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-C1: EQUIVALENCE single-side write across call + return read (both directions)."""
    sources = {"m2_equiv.f": M2_EQUIV_SRC}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, "m2_equiv", sources
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path, out_dir, cpp_files, compiler=compiler, opt="-O3", alias_flag=alias_flag
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-EQUIV {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [3.0, 7.0, 1082130432.0]


M2_COMPLEX_REAL_SRC = """\
      PROGRAM M2_CPLX_REAL
      IMPLICIT NONE
      COMPLEX(4) :: Z4(2)
      COMPLEX(8) :: Z8(2)
      Z4(1) = (1.0, 2.0)
      Z4(2) = (3.0, 4.0)
      Z8(1) = (1.0D0, 2.0D0)
      Z8(2) = (3.0D0, 4.0D0)
      CALL M2_SET_R4(Z4, 4)
      CALL M2_SET_R8(Z8, 4)
      WRITE(*,'(1X,4F10.3)') REAL(Z4(1)), AIMAG(Z4(1)),
     &                       REAL(Z4(2)), AIMAG(Z4(2))
      WRITE(*,'(1X,4F10.3)') DBLE(Z8(1)), DIMAG(Z8(1)),
     &                       DBLE(Z8(2)), DIMAG(Z8(2))
      END PROGRAM

      SUBROUTINE M2_SET_R4(R, N)
      IMPLICIT NONE
      INTEGER :: N, I
      REAL(4) :: R(N)
      DO I = 1, N
        R(I) = REAL(I * 10, 4)
      END DO
      END SUBROUTINE

      SUBROUTINE M2_SET_R8(R, N)
      IMPLICIT NONE
      INTEGER :: N, I
      REAL(8) :: R(N)
      DO I = 1, N
        R(I) = DBLE(I * 11)
      END DO
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2_complex_to_real_legacy_extension(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-H2: COMPLEX actual passed to REAL dummy (-fallow-argument-mismatch)."""
    sources = {"m2_cplx.f": M2_COMPLEX_REAL_SRC}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache,
        tmp_path_factory,
        "m2_cplx",
        sources,
        gfortran_extra=["-fallow-argument-mismatch"],
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path, out_dir, cpp_files, compiler=compiler, opt="-O3", alias_flag=alias_flag
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-COMPLEX->REAL {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [10.0, 20.0, 30.0, 40.0, 11.0, 22.0, 33.0, 44.0]


M2_CRAY_PTR_SRC = """\
      PROGRAM M2_CRAY
      IMPLICIT NONE
      REAL(4) :: F(4)
      INTEGER(8) :: IPTR
      INTEGER(4) :: PTEE(4)
      POINTER (IPTR, PTEE)
      F(1) = 1.0
      F(2) = 2.0
      IPTR = LOC(F)
      PTEE(1) = 1077936128
      CALL M2_CRAY_WR(IPTR)
      WRITE(*,'(1X,2F14.6)') F(1), F(2)
      END PROGRAM

      SUBROUTINE M2_CRAY_WR(PTR_IN)
      IMPLICIT NONE
      INTEGER(8) :: PTR_IN, LPTR
      INTEGER(4) :: P(4)
      POINTER (LPTR, P)
      LPTR = PTR_IN
      P(2) = 1086324736
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2_cray_pointer_cross_type_write_read(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-C4: Cray pointer cross-type write/read (local + across subroutine call)."""
    sources = {"m2_cray.f": M2_CRAY_PTR_SRC}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, "m2_cray", sources, gfortran_extra=["-fcray-pointer"]
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path, out_dir, cpp_files, compiler=compiler, opt="-O3", alias_flag=alias_flag
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-CRAY {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [3.0, 6.0]


# ═════════════════════════════════════════════════════════════════════════════
# M2-A: Mixed-source & boundary aliasing adversarial tests
# ═════════════════════════════════════════════════════════════════════════════

M2A_COMMON_DUMMY_A = """\
      PROGRAM M2A_COM_DUM
      IMPLICIT NONE
      REAL(4) :: F(4)
      COMMON /M2ABLK/ F
      F(1) = 1.0
      F(2) = 2.0
      CALL M2A_STEP_B()
      WRITE(*,'(1X,2F14.6)') F(1), F(2)
      END PROGRAM
"""

M2A_COMMON_DUMMY_B = """\
      SUBROUTINE M2A_STEP_B()
      IMPLICIT NONE
      INTEGER(4) :: IW(4)
      COMMON /M2ABLK/ IW
      CALL M2A_LEAF_SET(IW)
      END SUBROUTINE

      SUBROUTINE M2A_LEAF_SET(A)
      IMPLICIT NONE
      INTEGER(4) :: A(*)
      A(1) = 1077936128
      A(2) = 1091567616
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2a_cross_unit_common_plus_single_side_dummy_return(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-A1: cross-unit COMMON global view + single-side dummy write + return read."""
    sources = {"m2a_unit_a.f": M2A_COMMON_DUMMY_A, "m2a_unit_b.f": M2A_COMMON_DUMMY_B}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, "m2a_com_dum", sources, separate_tu=True
    )
    emitted_names = {p.name for p in cpp_files}
    assert {"m2a_unit_a.cpp", "m2a_unit_b.cpp"}.issubset(emitted_names), emitted_names
    cpp_out = _compile_and_run_cpp(
        tmp_path,
        out_dir,
        cpp_files,
        compiler=compiler,
        opt="-O3",
        alias_flag=alias_flag,
        separate_tu=True,
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-A1 {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [3.0, 9.0]


M2A_DERIVED_MEMBER_SRC = """\
      PROGRAM M2A_DERIVED
      IMPLICIT NONE
      TYPE :: PAIR_T
        SEQUENCE
        REAL(4) :: X
        REAL(4) :: Y
      END TYPE PAIR_T
      TYPE(PAIR_T) :: P
      INTEGER(4) :: IBUF(2)
      EQUIVALENCE (P, IBUF)
      P%X = 1.0
      P%Y = 2.0
      CALL M2A_WR_PAIR(IBUF)
      WRITE(*,'(1X,2F14.6)') P%X, P%Y
      END PROGRAM

      SUBROUTINE M2A_WR_PAIR(A)
      IMPLICIT NONE
      INTEGER(4) :: A(2)
      A(1) = 1077936128
      A(2) = 1084227584
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2a_derived_type_member_storage_association(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-A2: SEQUENCE derived-type member storage association overlap."""
    sources = {"m2a_derived.f90": M2A_DERIVED_MEMBER_SRC}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, "m2a_derived", sources
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path, out_dir, cpp_files, compiler=compiler, opt="-O3", alias_flag=alias_flag
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-A2 {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [3.0, 5.0]


M2A_PARTIAL_OFFSET_SRC = """\
      PROGRAM M2A_PARTIAL
      IMPLICIT NONE
      REAL(8) :: D(2)
      INTEGER(4) :: I4(4)
      EQUIVALENCE (D(1), I4(1))
      D(1) = 1.0D0
      D(2) = 1.0D0
      CALL M2A_SET_WORD(I4(2), 1074266112)
      CALL M2A_SET_WORD(I4(4), -1072431104)
      WRITE(*,'(1X,2F14.6)') D(1), D(2)
      END PROGRAM

      SUBROUTINE M2A_SET_WORD(W, V)
      IMPLICIT NONE
      INTEGER(4) :: W, V
      W = V
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2a_nonzero_offset_differing_width_partial_overlap(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-A3: non-zero byte offset & differing-width partial overlap (REAL*8 vs INTEGER*4(2))."""
    sources = {"m2a_partial.f": M2A_PARTIAL_OFFSET_SRC}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, "m2a_partial", sources
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path, out_dir, cpp_files, compiler=compiler, opt="-O3", alias_flag=alias_flag
    )
    _assert_numeric_exact(cpp_out, fort_out, f"M2-A3 {compiler} {alias_flag}")
    assert _parse_floats(cpp_out) == [3.0, -5.0]


M2A_UNALIGNED_SRC = """\
      PROGRAM M2A_UNALIGNED
      IMPLICIT NONE
      CHARACTER*1 :: C(16)
      REAL(4) :: RW
      INTEGER(4) :: IW
      EQUIVALENCE (C(2), RW), (C(2), IW)
      C(1) = 'Z'
      RW = 1.0
      CALL M2A_SET_UNALIGNED(IW)
      WRITE(*,'(1X,A1,1X,F14.6)') C(1), RW
      END PROGRAM

      SUBROUTINE M2A_SET_UNALIGNED(A)
      IMPLICIT NONE
      INTEGER(4) :: A
      A = 1077936128
      END SUBROUTINE
"""


@pytest.mark.parametrize("alias_flag", ALIAS_MODES)
@pytest.mark.parametrize("compiler", CXX_COMPILERS)
def test_m2a_unaligned_byte_offset_safe_read_write(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    _case_cache: dict[str, tuple[str, Path, list[Path]]],
    compiler: str,
    alias_flag: str,
) -> None:
    """M2-A4: unaligned (+1 byte) EQUIVALENCE read/write must not UB or corrupt neighbors."""
    sources = {"m2a_unaligned.f": M2A_UNALIGNED_SRC}
    fort_out, out_dir, cpp_files = _prepare_case(
        _case_cache, tmp_path_factory, "m2a_unaligned", sources
    )
    cpp_out = _compile_and_run_cpp(
        tmp_path, out_dir, cpp_files, compiler=compiler, opt="-O3", alias_flag=alias_flag
    )
    assert cpp_out == fort_out, (
        f"M2-A4 {compiler} {alias_flag} mismatch: got={cpp_out!r} want={fort_out!r}"
    )
    assert cpp_out.startswith("Z")
    assert float(cpp_out.split()[1]) == pytest.approx(3.0, rel=0.0, abs=1e-6)


# ═════════════════════════════════════════════════════════════════════════════
# H2-Obs: Observational diagnostic probe (TWO_FN(F, IW) and COM_FN(F))
# Logs -O0 vs -O3 behavior WITHOUT asserting fixed output (violates F2018 §15.5.2.13).
# ═════════════════════════════════════════════════════════════════════════════

H2_OBS_TWO_FN_SRC = """\
      PROGRAM H2_OBS_TWO
      IMPLICIT NONE
      REAL(4) :: F(2), RES, TWO_FN
      INTEGER(4) :: IW(2)
      EQUIVALENCE (F, IW)
      F(1) = 0.0
      RES = TWO_FN(F, IW)
      WRITE(*,'(1X,F14.6)') RES
      END PROGRAM

      REAL(4) FUNCTION TWO_FN(F, IW)
      IMPLICIT NONE
      REAL(4) :: F(2)
      INTEGER(4) :: IW(2)
      F(1) = 1.0
      IW(1) = 1077936128
      TWO_FN = F(1)
      END FUNCTION
"""

H2_OBS_COM_FN_SRC = """\
      PROGRAM H2_OBS_COM
      IMPLICIT NONE
      REAL(4) :: F(2), RES, COM_FN
      COMMON /OBLK/ F
      F(1) = 0.0
      RES = COM_FN(F)
      WRITE(*,'(1X,F14.6)') RES
      END PROGRAM

      REAL(4) FUNCTION COM_FN(F)
      IMPLICIT NONE
      REAL(4) :: F(2)
      INTEGER(4) :: IW(2)
      COMMON /OBLK/ IW
      F(1) = 1.0
      IW(1) = 1077936128
      COM_FN = F(1)
      END FUNCTION
"""


@pytest.mark.parametrize(
    ("probe_name", "src"),
    [
        ("TWO_FN(F,IW)", H2_OBS_TWO_FN_SRC),
        ("COM_FN(F)", H2_OBS_COM_FN_SRC),
    ],
    ids=["TWO_FN", "COM_FN"],
)
def test_h2_obs_illegal_overlapping_dual_write_probe(
    tmp_path: Path, probe_name: str, src: str
) -> None:
    """H2-Obs: observational -O0 vs -O3 probe (logs values, never asserts fixed output)."""
    sources = {"probe.f": src}
    fort_o0 = _compile_and_run_gfortran(tmp_path, sources, opt="-O0")
    fort_o3 = _compile_and_run_gfortran(tmp_path, sources, opt="-O3")

    out_dir, cpp_files = _transpile_sources(tmp_path, sources)
    observations: dict[str, str] = {
        "gfortran -O0": fort_o0,
        "gfortran -O3": fort_o3,
    }
    for compiler in CXX_COMPILERS:
        for alias_flag in ALIAS_MODES:
            for opt in ("-O0", "-O3"):
                out = _compile_and_run_cpp(
                    tmp_path,
                    out_dir,
                    cpp_files,
                    compiler=compiler,
                    opt=opt,
                    alias_flag=alias_flag,
                )
                # Only verify the probe executes cleanly and prints a finite numeric value.
                val = float(out)
                assert val in (1.0, 3.0), (
                    f"H2-Obs {probe_name} unexpected non-binary value {val} for "
                    f"{compiler} {opt} {alias_flag}"
                )
                observations[f"{compiler} {opt} {alias_flag}"] = out

    summary = ", ".join(f"{k}={v}" for k, v in observations.items())
    LOGGER.info("H2-Obs [%s]: %s", probe_name, summary)
