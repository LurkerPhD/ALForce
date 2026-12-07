#!/usr/bin/env python3
"""Idempotently register deterministic CalculiX CTest cases in CMakeLists.txt."""

from pathlib import Path

CASES = [
    "achtel2", "achtel29", "achtel9", "achtelc", "achtelcas", "achteld",
    "achtelg", "achtelp", "acou2", "acou3", "acou4", "acou5", "acouquad",
    "aircolumn", "anipla", "anipla2", "anipla3", "anipla4", "anipla5",
    "anipla_nl_dy_imp", "anipla_nl_st", "aniso", "artery1", "artery2",
    "artery3", "artery4", "artery5", "ax6", "ax6ht",
]

RUNNER = "/home/lurker/deepf2c/scripts_v2/util/corpus_setup/run_calculix_case.py"

cm = Path("CMakeLists.txt")
text = cm.read_text(encoding="utf-8")
if "include(CTest)" not in text:
    lines = ["", "include(CTest)", "if(BUILD_TESTING)"]
    for c in CASES:
        lines.append(
            f"  add_test(NAME {c} COMMAND python3 {RUNNER} $<TARGET_FILE:CalculiX> ${{CMAKE_CURRENT_SOURCE_DIR}}/test {c})"
        )
    lines.append("endif()")
    cm.write_text(text + "\n".join(lines) + "\n", encoding="utf-8")
