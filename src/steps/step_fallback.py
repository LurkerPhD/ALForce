#!/usr/bin/env python3
"""
Step: FALLBACK — Generate fallback headers for unparseable files.

Reads survey.json and parse.json to identify files that failed to parse.
For each such file, generates a .h with extern "C" declarations extracted
from the regex-based scan in the survey step.

Also generates an empty .cpp so the build system can track the artifact.

Input:  survey.json, parse.json
Output: fallback.json (manifest of generated headers)
"""
import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from pathlib import Path
from src.pipeline_utils import read_json, write_json, setup_logging


# ── Regex for scanning subroutine names ──────────────────────
_RE_SUB = re.compile(r'^\s*subroutine\s+(\w+)', re.I | re.M)
_RE_FUNC_TYPED = re.compile(
    r'^\s*(?:integer|real|double\s*precision|complex|logical|character)'
    r'(?:\s*\*?\s*\d+)?\s+\w+\s*function\s+(\w+)\s*\(', re.I | re.M)


def _fallback_header(filename: str, func_names: list) -> str:
    """Generate a .h file with extern 'C' declarations for the given functions."""
    guard = filename.replace(".", "_").replace("-", "_").upper()
    lines = [
        f"// Fallback header for unparseable Fortran file: {filename}",
        f"#ifndef F2C_FALLBACK_{guard}_H",
        f"#define F2C_FALLBACK_{guard}_H",
        "",
        '#include "runtime/common.h"',
        '#include "runtime/abi_mangle.h"',
        "",
        'extern "C" {',
    ]
    for func_name in sorted(set(func_names)):
        safe = func_name.replace("-", "_")
        lines.append(f"void F2C_ABI_PROC({safe})();")
    lines.append("}")
    lines.append("")
    lines.append(f"#endif // F2C_FALLBACK_{guard}_H")
    lines.append("")
    return "\n".join(lines)


def _fallback_cpp(filename: str, func_names: list) -> str:
    """Generate a placeholder .cpp to accompany the fallback .h."""
    lines = [
        f"// Fallback stub for unparseable Fortran file: {filename}",
        f'#include "runtime/common.h"',
        f'#include "runtime/abi_mangle.h"',
        f'#include "{filename.replace(".f", ".h")}"' if filename.endswith(".f") else "",
        "",
        'extern "C" {',
    ]
    for func_name in sorted(set(func_names)):
        safe = func_name.replace("-", "_")
        lines.append(f"void F2C_ABI_PROC({safe})() {{}}")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def _scan_source(source_path: str) -> list:
    """Regex-scan a source file for subroutine/function names."""
    if not os.path.isfile(source_path):
        return []
    with open(source_path, 'r', errors='replace') as f:
        text = f.read()
    names = []
    seen = set()
    for m in _RE_SUB.finditer(text):
        name = m.group(1).lower()
        if name not in seen:
            seen.add(name)
            names.append(name)
    for m in _RE_FUNC_TYPED.finditer(text):
        name = m.group(1).lower()
        if name not in seen:
            seen.add(name)
            names.append(name)
    for m in re.finditer(r'^\s*function\s+(\w+)\s*\(', text, re.I | re.M):
        name = m.group(1).lower()
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def main():
    parser = argparse.ArgumentParser(
        description="Step: Generate fallback headers for unparseable files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default="f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step_fallback")

    # Read survey and parse results
    survey = read_json(args.work_dir, "survey.json")
    parse_result = read_json(args.work_dir, "parse.json")
    if not survey or not parse_result:
        print("ERROR: survey.json or parse.json not found", file=sys.stderr)
        sys.exit(1)

    # Build map: filename → source_path from survey
    file_path_map = {}
    for f_info in survey.get("files", []):
        file_path_map[os.path.basename(f_info["filename"])] = f_info["filepath"]

    # Identify failed files from parse.json
    failed_files = []
    for f_info in parse_result.get("files", []):
        if f_info.get("status") == "error":
            src_path = f_info.get("source_path", "")
            failed_files.append({
                "id": f_info.get("id", ""),
                "source_path": src_path,
                "filename": os.path.basename(src_path),
                "errors": f_info.get("errors", []),
            })

    if not failed_files:
        print("No parse failures — no fallback headers needed")
        write_json(args.work_dir, "fallback.json", {
            "step": "fallback",
            "files": [],
        })
        return

    os.makedirs(args.output_dir, exist_ok=True)

    outputs = []
    for ff in failed_files:
        source_path = ff["source_path"]
        func_names = _scan_source(source_path)
        base = os.path.splitext(ff["filename"])[0]

        # Write .h
        hdr_content = _fallback_header(ff["filename"], func_names)
        hdr_path = os.path.join(args.output_dir, f"{base}.h")
        with open(hdr_path, "w") as f:
            f.write(hdr_content)

        # Write .cpp (empty stub for build system tracking)
        cpp_content = _fallback_cpp(ff["filename"], func_names)
        cpp_path = os.path.join(args.output_dir, f"{base}.cpp")
        with open(cpp_path, "w") as f:
            f.write(cpp_content)

        outputs.append({
            "file": cpp_path,
            "header": hdr_path,
            "source_path": source_path,
            "functions": func_names,
        })
        print(f"  Fallback: {ff['filename']} → {base}.h ({len(func_names)} functions)")

    fallback_result = {
        "step": "fallback",
        "files": outputs,
        "total": len(outputs),
    }
    write_json(args.work_dir, "fallback.json", fallback_result)
    print(f"Generated {len(outputs)} fallback file(s)")


if __name__ == "__main__":
    main()
