"""Unit tests for CLI UX: cache invalidation, runtime copy, build hints, and --emit-cmake."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_alforce(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    return subprocess.run(
        [sys.executable, "-m", "alforce.pipeline", *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_edited_source_retranspiles_without_force(tmp_path: Path) -> None:
    src = tmp_path / "hello.f90"
    out = tmp_path / "out"
    src.write_text('program hello\n  print *, "version 1"\nend program\n', encoding="utf-8")

    r1 = _run_alforce(str(src), "-o", str(out), cwd=tmp_path)
    assert r1.returncode == 0, r1.stderr
    assert '"version 1"' in (out / "hello.cpp").read_text(encoding="utf-8")

    src.write_text('program hello\n  print *, "version 2"\nend program\n', encoding="utf-8")
    r2 = _run_alforce(str(src), "-o", str(out), cwd=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert '"version 2"' in (out / "hello.cpp").read_text(encoding="utf-8")
    assert "[SKIP]" not in r2.stdout


def test_different_input_file_in_same_output_dir_retranspiles(tmp_path: Path) -> None:
    f1 = tmp_path / "first.f90"
    f2 = tmp_path / "second.f90"
    out = tmp_path / "out"
    f1.write_text('program p1\n  print *, "one"\nend program\n', encoding="utf-8")
    f2.write_text('program p2\n  print *, "two"\nend program\n', encoding="utf-8")

    assert _run_alforce(str(f1), "-o", str(out), cwd=tmp_path).returncode == 0
    assert (out / "first.cpp").is_file()

    r2 = _run_alforce(str(f2), "-o", str(out), cwd=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert (out / "second.cpp").is_file()
    assert '"two"' in (out / "second.cpp").read_text(encoding="utf-8")


def test_changed_flag_retranspiles_without_force(tmp_path: Path) -> None:
    src = tmp_path / "kinds.f90"
    out = tmp_path / "out"
    src.write_text("program kinds\n  integer :: x = 1\n  print *, x\nend program\n", encoding="utf-8")

    assert _run_alforce(str(src), "-o", str(out), cwd=tmp_path).returncode == 0
    r2 = _run_alforce(str(src), "-o", str(out), "--int8", cwd=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert "[SKIP]" not in r2.stdout


def test_unchanged_inputs_skip_cleanly(tmp_path: Path) -> None:
    src = tmp_path / "same.f90"
    out = tmp_path / "out"
    src.write_text('program same\n  print *, "ok"\nend program\n', encoding="utf-8")

    assert _run_alforce(str(src), "-o", str(out), cwd=tmp_path).returncode == 0
    r2 = _run_alforce(str(src), "-o", str(out), cwd=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert "[SKIP]" in r2.stdout


def test_deleted_output_file_regenerates_without_force(tmp_path: Path) -> None:
    src = tmp_path / "regen.f90"
    out = tmp_path / "out"
    src.write_text('program regen\n  print *, "ok"\nend program\n', encoding="utf-8")

    assert _run_alforce(str(src), "-o", str(out), cwd=tmp_path).returncode == 0
    (out / "regen.cpp").unlink()
    r2 = _run_alforce(str(src), "-o", str(out), cwd=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert (out / "regen.cpp").is_file()


def test_copy_runtime_creates_portable_headers_without_markdown(tmp_path: Path) -> None:
    src = tmp_path / "rt.f90"
    out = tmp_path / "out"
    src.write_text('program rt\n  print *, "rt"\nend program\n', encoding="utf-8")

    r = _run_alforce(str(src), "-o", str(out), "--copy-runtime", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    rt_dir = out / "runtime"
    assert rt_dir.is_dir() and not rt_dir.is_symlink()
    assert (rt_dir / "common.h").is_file()
    assert not list(rt_dir.glob("*.md"))


def test_matmul_hint_and_emit_cmake_build(tmp_path: Path) -> None:
    src_dir = tmp_path / "proj"
    src_dir.mkdir()
    (src_dir / "m.f90").write_text(
        "module m\n  implicit none\ncontains\n"
        "  subroutine calc(a, b, c)\n"
        "    real(8), intent(in) :: a(2,2), b(2,2)\n"
        "    real(8), intent(out) :: c(2,2)\n"
        "    c = matmul(a, b)\n"
        "  end subroutine\nend module\n",
        encoding="utf-8",
    )
    (src_dir / "main.f90").write_text(
        "program main\n  use m\n  implicit none\n"
        "  real(8) :: a(2,2), b(2,2), c(2,2)\n"
        "  a = 1.0d0; b = 2.0d0\n"
        "  call calc(a, b, c)\n"
        "  print *, c(1,1)\nend program\n",
        encoding="utf-8",
    )

    out_gxx = tmp_path / "out_gxx"
    r1 = _run_alforce(str(src_dir), "-o", str(out_gxx), cwd=tmp_path)
    assert r1.returncode == 0, r1.stderr
    assert "-DF2C_NO_BLAS" in r1.stdout
    assert "Compile with:" in r1.stdout

    cmake = shutil.which("cmake")
    gxx = shutil.which("g++")
    if not cmake or not gxx:
        pytest.skip("cmake or g++ not installed")

    out_cm = tmp_path / "out_cm"
    r2 = _run_alforce(str(src_dir), "-o", str(out_cm), "--emit-cmake", cwd=tmp_path)
    assert r2.returncode == 0, r2.stderr
    assert (out_cm / "CMakeLists.txt").is_file()
    assert "cmake --build" in r2.stdout

    bld = out_cm / "build"
    subprocess.run([cmake, "-S", str(out_cm), "-B", str(bld)], check=True, capture_output=True, text=True)
    subprocess.run([cmake, "--build", str(bld)], check=True, capture_output=True, text=True)
    run_res = subprocess.run([str(bld / "alforce_app")], check=True, capture_output=True, text=True)
    assert "4.0" in run_res.stdout


def test_help_shows_grouped_sections(tmp_path: Path) -> None:
    r = _run_alforce("--help", cwd=tmp_path)
    assert r.returncode == 0
    for heading in (
        "Input & Output:",
        "Fortran Dialect & ABI:",
        "Multi-file & Large Projects:",
        "Pipeline Control:",
        "Internal / Debugging:",
    ):
        assert heading in r.stdout
