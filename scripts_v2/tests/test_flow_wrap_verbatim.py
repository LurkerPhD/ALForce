"""Regression test for _flow_wrap_tests ctest regex anchor and isolated_run_dir."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts_v2" / "util"))

import f2c_diff  # noqa: E402

PROJECT = """\
cmake_minimum_required(VERSION 3.16)
project(mini_wrap_probe LANGUAGES C CXX Fortran)
include("{repo}/tests/cmake/alforce_test.cmake")
alforce_setup()
enable_testing()
add_test(NAME "foo" COMMAND ${{CMAKE_COMMAND}} -E true)
add_test(NAME "foo_variant" COMMAND ${{CMAKE_COMMAND}} -E true)
"""


def test_flow_wrap_tests_preserves_regex_end_anchor():
    root = REPO / "build_unit_wrap_verbatim_probe"
    shutil.rmtree(root, ignore_errors=True)
    try:
        root.mkdir(parents=True)
        (root / "CMakeLists.txt").write_text(PROJECT.format(repo=REPO))
        build = root / "_b"
        r = subprocess.run(
            ["cmake", "-G", "Ninja", "-S", str(root), "-B", str(build)],
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        cmds = subprocess.run(
            ["ninja", "-t", "commands", "gen/foo/verdict.txt"],
            cwd=build,
            capture_output=True,
            text=True,
        )
        assert cmds.returncode == 0, cmds.stdout + cmds.stderr
        assert '"^foo\\$"' in cmds.stdout or "^foo$" in cmds.stdout, (
            f"expected ctest regex '^foo$' to keep trailing $, got:\n{cmds.stdout}"
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_isolated_run_dir_returns_unique_dirs(tmp_path):
    fake_exe = tmp_path / "prog_cpp"
    fake_exe.write_text("")
    d1 = Path(f2c_diff.isolated_run_dir(str(fake_exe)))
    d2 = Path(f2c_diff.isolated_run_dir(str(fake_exe)))
    try:
        assert d1 != d2
        assert d1.is_dir() and d2.is_dir()
    finally:
        shutil.rmtree(d1, ignore_errors=True)
        shutil.rmtree(d2, ignore_errors=True)
