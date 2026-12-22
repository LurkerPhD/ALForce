"""Regression guards for runtime PCH macro consistency (audit S5)."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_flow_cmake_keeps_pch_and_consumer_compile_defs_aligned() -> None:
    cmake = (REPO_ROOT / "scripts_v2" / "flow" / "flow_cmake.cmake").read_text(encoding="utf-8")
    pch_defs = re.findall(
        r"target_compile_definitions\(f2c_runtime_pch\s+PRIVATE\s+([^)]+)\)",
        cmake,
    )
    assert pch_defs == ["${F2C_RT_DEFS} ${F2C_BLAS_DEFS} F2C_RUNTIME_EXTERN"], pch_defs

    lib_defs = re.findall(
        r"target_compile_definitions\(f2c_runtime_lib\s+PRIVATE\s+([^)]+)\)",
        cmake,
    )
    assert lib_defs == ["${F2C_RT_DEFS} ${F2C_BLAS_DEFS}"], lib_defs

    reuse_targets = re.findall(
        r"target_precompile_headers\(([^\s)]+)\s+REUSE_FROM\s+f2c_runtime_pch\)",
        cmake,
    )
    assert reuse_targets, "expected at least one target reusing f2c_runtime_pch"
    for target in reuse_targets:
        pat = rf"target_compile_definitions\({re.escape(target)}\s+PRIVATE\s+([^)]+)\)"
        found = re.findall(pat, cmake)
        assert pch_defs[0] in found, (target, found)


def test_common_h_f2c_no_macros_remain_include_opt_outs() -> None:
    """Confirm no new semantic F2C_NO_* toggle slipped into common.h without PCH isolation."""
    common_h = (REPO_ROOT / "src" / "alforce" / "runtime" / "common.h").read_text(encoding="utf-8")
    macros = set(re.findall(r"\b(F2C_NO_[A-Z0-9_]+)\b", common_h))
    allowed = {
        "F2C_NO_UNIQUE_ADDRESS",
        "F2C_NO_POLY",
        "F2C_NO_WRITE",
        "F2C_NO_IO",
        "F2C_NO_NAMELIST",
    }
    assert macros <= allowed, f"unexpected F2C_NO_* macro(s) in common.h: {sorted(macros - allowed)}"
