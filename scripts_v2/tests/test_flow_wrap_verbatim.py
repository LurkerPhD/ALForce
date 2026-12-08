"""Regression tests for _flow_wrap_tests, shard probing, intel_env cache, and ninja_log delta."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts_v2"))
sys.path.insert(0, str(REPO / "scripts_v2" / "util"))

import f2c_diff  # noqa: E402
from edd import runner  # noqa: E402
from flow import run as flow_run  # noqa: E402

PROJECT = """\
cmake_minimum_required(VERSION 3.16)
project(mini_wrap_probe LANGUAGES C CXX Fortran)
include("{repo}/tests/cmake/alforce_test.cmake")
alforce_setup()
enable_testing()
add_test(NAME "foo" COMMAND ${{CMAKE_COMMAND}} -E true)
add_test(NAME "foo_variant" COMMAND ${{CMAKE_COMMAND}} -E true)
add_test(NAME "case+two" COMMAND ${{CMAKE_COMMAND}} -E false)
"""


def test_flow_wrap_tests_preserves_regex_end_anchor_and_escapes_plus():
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
        assert "--no-tests=error" in cmds.stdout
        assert '"^foo\\$"' in cmds.stdout or "^foo$" in cmds.stdout, (
            f"expected ctest regex '^foo$' to keep trailing $, got:\n{cmds.stdout}"
        )

        # case+two must fail instead of matching 0 tests and reporting PASS
        nj = subprocess.run(
            ["ninja", "gen/case+two/verdict.txt"],
            cwd=build,
            capture_output=True,
            text=True,
        )
        assert nj.returncode == 0, nj.stdout + nj.stderr
        assert (build / "gen" / "case+two" / "verdict.txt").read_text().strip() == "FAIL"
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


def test_flow_add_gen_ignores_shards_in_comment():
    root = REPO / "build_unit_gen_comment_probe"
    shutil.rmtree(root, ignore_errors=True)
    try:
        (root / "gencomment").mkdir(parents=True)
        (root / "gencomment" / "gen.py").write_text(
            "import argparse\n"
            "# NOTE: this generator does NOT support --shards\n"
            "ap = argparse.ArgumentParser()\n"
            "ap.add_argument('-o', '--out', required=True)\n"
            "args = ap.parse_args()\n"
            "open(args.out, 'w').write('PROGRAM P\\nEND\\n')\n"
        )
        (root / "gencomment" / "check.py").write_text("raise SystemExit(0)\n")
        (root / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.16)\n"
            "project(gen_comment_probe LANGUAGES C CXX Fortran)\n"
            f'include("{REPO}/tests/cmake/alforce_test.cmake")\n'
            "alforce_setup()\n"
            "enable_testing()\n"
            'alforce_add_generated(mini_gen "${CMAKE_CURRENT_SOURCE_DIR}/gencomment/gen.py"\n'
            '                               "${CMAKE_CURRENT_SOURCE_DIR}/gencomment/check.py")\n'
        )
        build = root / "_b"
        r = subprocess.run(
            ["cmake", "-G", "Ninja", "-S", str(root), "-B", str(build)],
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stdout + r.stderr
        cmds = subprocess.run(
            ["ninja", "-t", "commands", "f2c_mini_gen_cpp"],
            cwd=build,
            capture_output=True,
            text=True,
        )
        assert cmds.returncode == 0, cmds.stdout + cmds.stderr
        assert "--shards" not in cmds.stdout, cmds.stdout
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_intel_env_respects_ld_library_path_changes(monkeypatch):
    runner._INTEL_ENV_CACHE.clear()
    monkeypatch.delenv("SETVARS_COMPLETED", raising=False)
    monkeypatch.setenv("ONEAPI_SETVARS", "/nonexistent_setvars_xyz.sh")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/path/one")
    monkeypatch.setenv("UNRELATED_TEST_VAR", "v1")
    e1 = runner.intel_env()
    assert e1["LD_LIBRARY_PATH"] == "/path/one"
    assert e1["UNRELATED_TEST_VAR"] == "v1"

    monkeypatch.setenv("LD_LIBRARY_PATH", "/path/two")
    monkeypatch.setenv("UNRELATED_TEST_VAR", "v2")
    e2 = runner.intel_env()
    assert e2["LD_LIBRARY_PATH"] == "/path/two"
    assert e2["UNRELATED_TEST_VAR"] == "v2"


def test_ninja_log_elapsed_ignores_prior_entries(tmp_path):
    nlog = tmp_path / ".ninja_log"
    nlog.write_text("# ninja log v5\n10\t24\t100\tgen/alpha/verdict.txt\thash1\n")
    offset = nlog.stat().st_size
    assert flow_run._test_elapsed_from_ninja_log(tmp_path, start_offset=offset) == {}

    with nlog.open("a") as fh:
        fh.write("100\t155\t200\tgen/beta/verdict.txt\thash2\n")
    assert flow_run._test_elapsed_from_ninja_log(tmp_path, start_offset=offset) == {
        "beta": 0.055
    }
