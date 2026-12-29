"""ASan test for gap_call_slot_opt_ptr_arr_in_explicit (_call_slot.py:2880-2927).

Verifies that hoisted optional pointer-array temporaries (section_arg and
char_array_pack) outlive the callee invocation without use-after-free and
that character lengths stay in scope and guarded when disassociated.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
F90_PATH = REPO_ROOT / "tests" / "e2e_single" / "gap_call_slot_opt_ptr_arr_in_explicit.f90"


def test_opt_ptr_arr_in_explicit_no_uaf_under_asan(tmp_path: Path) -> None:
    gf_exe = tmp_path / "ref_gf"
    gf_comp = subprocess.run(
        ["gfortran", "-O2", "-J", str(tmp_path), str(F90_PATH), "-o", str(gf_exe)],
        capture_output=True,
        text=True,
    )
    assert gf_comp.returncode == 0, gf_comp.stderr
    gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True)
    assert gf_run.returncode == 0, gf_run.stderr

    ctx, result, _ = _run_bound_pipeline(F90_PATH, fail_fast=True)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(F90_PATH)]
    (tmp_path / f"{F90_PATH.stem}.h").write_text(emitted["h"], encoding="utf-8")
    cpp = tmp_path / f"{F90_PATH.stem}.cpp"
    cpp.write_text(emitted["cpp"], encoding="utf-8")

    cxx_exe = tmp_path / "cxx_asan"
    cxx_comp = subprocess.run(
        [
            "g++",
            "-std=c++17",
            "-O1",
            "-fsanitize=address,undefined",
            "-fno-omit-frame-pointer",
            "-fno-strict-aliasing",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp),
            "-o",
            str(cxx_exe),
        ],
        capture_output=True,
        text=True,
    )
    assert cxx_comp.returncode == 0, f"{cxx_comp.stderr}\n{emitted['cpp']}"

    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    cxx_run = subprocess.run([str(cxx_exe)], capture_output=True, text=True, env=env)
    assert cxx_run.returncode == 0, f"stderr:\n{cxx_run.stderr}\ncpp:\n{emitted['cpp']}"
    assert cxx_run.stderr == "", cxx_run.stderr
    assert cxx_run.stdout == gf_run.stdout
