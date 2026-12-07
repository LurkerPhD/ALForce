"""Compile hints and optional CMakeLists.txt generation for emitted C++."""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List


@dataclass(frozen=True)
class GeneratedBuildInfo:
    """Features detected in generated C++ that affect compile/link flags."""

    uses_matmul: bool = False
    uses_openmp: bool = False
    has_main: bool = False


_MAIN_RE = re.compile(r"\bint\s+main\s*\(")
_MATMUL_RE = re.compile(r"\bf2c::matmul\b|\bmatmul\s*\(")
_IGNORED_PARTS = {".f2c_work", "runtime", "CMakeFiles", "build"}


def collect_emitted_cpp_files(output_dir: str) -> List[Path]:
    """Return sorted emitted ``.cpp`` files under *output_dir*."""
    out = Path(output_dir)
    if not out.is_dir():
        return []
    found: List[Path] = []
    for p in sorted(out.rglob("*.cpp")):
        rel_parts = p.relative_to(out).parts
        if any(part in _IGNORED_PARTS for part in rel_parts):
            continue
        found.append(p)
    return found


def analyze_generated_cpp(cpp_files: List[Path]) -> GeneratedBuildInfo:
    """Scan generated ``.cpp`` files for MATMUL, OpenMP, and ``main()``."""
    uses_matmul = False
    uses_openmp = False
    has_main = False
    for path in cpp_files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not uses_matmul and _MATMUL_RE.search(text):
            uses_matmul = True
        if not uses_openmp and "#pragma omp" in text:
            uses_openmp = True
        if not has_main and _MAIN_RE.search(text):
            has_main = True
        if uses_matmul and uses_openmp and has_main:
            break
    return GeneratedBuildInfo(
        uses_matmul=uses_matmul,
        uses_openmp=uses_openmp,
        has_main=has_main,
    )


def _abi_macro(fc: str) -> str:
    return "F2C_ABI_IFORT" if fc.lower() in ("ifort", "ifx") else "F2C_ABI_GFORTRAN"


def write_cmakelists(
    output_dir: str,
    cpp_files: List[Path],
    fc: str,
    info: GeneratedBuildInfo,
) -> Path:
    """Write a standalone ``CMakeLists.txt`` into *output_dir*."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    cmake_path = out / "CMakeLists.txt"

    rel_srcs = [p.relative_to(out).as_posix() for p in cpp_files]
    target_name = "alforce_app" if info.has_main else "alforce_lib"
    target_decl = (
        f"add_executable({target_name}\n"
        if info.has_main
        else f"add_library({target_name} STATIC\n"
    )
    src_lines = "".join(f'  "${{CMAKE_CURRENT_SOURCE_DIR}}/{s}"\n' for s in rel_srcs)

    lines: List[str] = [
        "cmake_minimum_required(VERSION 3.16)",
        "project(alforce_generated LANGUAGES CXX)",
        "",
        "set(CMAKE_CXX_STANDARD 17)",
        "set(CMAKE_CXX_STANDARD_REQUIRED ON)",
        "",
        target_decl + src_lines + ")",
        "",
        f'target_include_directories({target_name} PRIVATE "${{CMAKE_CURRENT_SOURCE_DIR}}")',
        f"target_compile_definitions({target_name} PRIVATE {_abi_macro(fc)})",
        "if(CMAKE_CXX_COMPILER_ID MATCHES \"GNU|Clang\")",
        f"  target_compile_options({target_name} PRIVATE -fno-strict-aliasing)",
        "endif()",
    ]

    if info.uses_matmul:
        lines.extend([
            "",
            "find_library(ALFORCE_BLAS NAMES openblas cblas)",
            "if(ALFORCE_BLAS)",
            f"  target_link_libraries({target_name} PRIVATE ${{ALFORCE_BLAS}})",
            "else()",
            f"  target_compile_definitions({target_name} PRIVATE F2C_NO_BLAS)",
            "endif()",
        ])

    if info.uses_openmp:
        lines.extend([
            "",
            "find_package(OpenMP REQUIRED)",
            f"target_link_libraries({target_name} PRIVATE OpenMP::OpenMP_CXX)",
        ])

    cmake_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cmake_path


def format_compile_hint(
    output_dir: str,
    cpp_files: List[Path],
    fc: str,
    info: GeneratedBuildInfo,
    emitted_cmake: bool = False,
) -> str:
    """Return a concise, copy-pasteable build hint for the generated C++."""
    if not cpp_files:
        return ""

    out_disp = output_dir.rstrip("/") or "."
    if emitted_cmake:
        q_out = shlex.quote(out_disp)
        q_bld = shlex.quote(os.path.join(out_disp, "build"))
        return "\n".join([
            f"Generated {os.path.join(out_disp, 'CMakeLists.txt')}",
            "Build with:",
            f"  cmake -S {q_out} -B {q_bld} && cmake --build {q_bld}",
        ])

    if len(cpp_files) > 8:
        q_out = shlex.quote(out_disp)
        return (
            f"Generated {len(cpp_files)} .cpp files under {out_disp}/. "
            f"Pass --emit-cmake to generate {os.path.join(out_disp, 'CMakeLists.txt')}, "
            f"or build with CMake/g++ (-std=c++17 -fno-strict-aliasing -D{_abi_macro(fc)}"
            + (" -DF2C_NO_BLAS" if info.uses_matmul else "")
            + (" -fopenmp" if info.uses_openmp else "")
            + f" -I {q_out})."
        )

    cmd_parts: List[str] = [
        "g++",
        "-std=c++17",
        "-O2",
        "-fno-strict-aliasing",
        f"-D{_abi_macro(fc)}",
    ]
    if info.uses_matmul:
        cmd_parts.append("-DF2C_NO_BLAS")
    if info.uses_openmp:
        cmd_parts.append("-fopenmp")
    cmd_parts.extend(["-I", shlex.quote(out_disp)])
    for p in cpp_files:
        cmd_parts.append(shlex.quote(str(p)))
    if info.has_main:
        cmd_parts.extend(["-o", shlex.quote(os.path.join(out_disp, "a.out"))])
    else:
        cmd_parts.append("-c")

    lines = ["Compile with:", "  " + " ".join(cmd_parts)]
    if info.uses_matmul:
        lines.append("  (Tip: replace -DF2C_NO_BLAS with -lopenblas for BLAS-accelerated MATMUL.)")
    return "\n".join(lines)
