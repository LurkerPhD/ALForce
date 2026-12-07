#!/usr/bin/env python3
"""
Step: FALLBACK — Generate fallback headers for unparseable files.

Reads survey.json and parse.json to identify files that failed to parse.
For each such file, generates a .h with extern "C" declarations extracted
from the regex-based scan in the survey step.

Also generates an empty .cpp so the build system can track the artifact.

Input:  survey.json, parse.json
Output: fallback.json (manifest of generated headers)

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import os
import re

import argparse
from alforce.pipeline_utils import read_json, write_json, setup_logging, PipelineError


# ── Regex for scanning subroutine names ──────────────────────
_RE_SUB = re.compile(r'^\s*subroutine\s+(\w+)', re.I | re.M)
_RE_FUNC_TYPED = re.compile(
    r'^\s*(?:integer|real|double\s*precision|complex|logical|character)'
    r'(?:\s*\*?\s*\d+)?\s+\w+\s*function\s+(\w+)\s*\(', re.I | re.M)


def _rel_output_path(source_path: str,
                     tree_roots: list[str] | None = None) -> str:
    """The output-relative path of *source_path*, without its extension.

    Uses the one layout rule (see src.output_layout): the file's path below
    the root of its own tree, so ``Source/mis/alg.f`` → ``mis/alg``.

    This used to split the path on the literal ``/source/`` component, which
    is one corpus's directory name rather than a rule: a tree that does not
    happen to contain a component spelled exactly ``source`` (case-sensitive)
    fell through to the bare basename, and a two-level tree lost its first
    component.  The roots are supplied by the caller when it has them; with
    none, the file's own parent is the "root", which is the flat case.
    """
    from pathlib import Path
    from alforce.output_layout import assign_dirs

    src = Path(source_path)
    if not str(source_path).strip():
        return ''
    d = assign_dirs([src], tree_roots or None).get(src.resolve(), '')
    base = os.path.splitext(src.name)[0]
    return f"{d}/{base}" if d else base


def _fallback_header(filename: str, func_names: list,
                     common_blocks: list | None = None) -> str:
    """Generate a .h file with ABI-compatible extern 'C' declarations
    and COMMON block extern references."""
    guard = filename.replace(".", "_").replace("-", "_").upper()
    lines = [
        f"// Fallback header for unconverted Fortran file: {filename}",
        f"#ifndef F2C_FALLBACK_{guard}_H",
        f"#define F2C_FALLBACK_{guard}_H",
        "",
        '#include "runtime/common.h"',
        '#include "runtime/abi_mangle.h"',
        "",
    ]
    # ── COMMON block extern declarations ──
    if common_blocks:
        lines.append('// COMMON block references')
        lines.append('extern "C" {')
        for cb in sorted(set(common_blocks), key=str.lower):
            safe_name = cb.replace("-", "_").lower()
            lines.append(f'    extern char {safe_name}_[];')
        lines.append('} // extern "C"')
        lines.append("")

    # ── ABI-compatible function declarations ──
    if func_names:
        lines.append('// ABI entry points (extern "C", void* convention)')
        lines.append('extern "C" {')
        for func_name in sorted(set(func_names)):
            safe = func_name.replace("-", "_")
            lines.append(f'void F2C_ABI_PROC({safe})(void);')
        lines.append('} // extern "C"')
        lines.append("")

    lines.append(f"#endif // F2C_FALLBACK_{guard}_H")
    return "\n".join(lines)


def _fallback_cpp(filename: str, func_names: list,
                  rel_base: str | None = None) -> str:
    """Generate a placeholder .cpp to accompany the fallback .h."""
    base = os.path.splitext(filename)[0]
    inc_path = (rel_base or base) + '.h'
    lines = [
        f"// Fallback stub for unconverted Fortran file: {filename}",
        '#include "runtime/common.h"',
        '#include "runtime/abi_mangle.h"',
        f'#include "{inc_path}"',
        "",
        'extern "C" {',
    ]
    for func_name in sorted(set(func_names)):
        safe = func_name.replace("-", "_")
        lines.append(f'void F2C_ABI_PROC({safe})(void) {{}}')
    lines.append("} // extern \"C\"")
    return "\n".join(lines) + "\n"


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


def run_fallback(
    work_dir: str,
    output_dir: str = ".f2c_output",
    tree_roots: list[str] | None = None,
    parse_result: dict | None = None,
) -> dict:
    """Generate fallback headers for unparseable files and write fallback.json."""
    setup_logging(work_dir, "step_fallback")

    survey = read_json(work_dir, "survey.json")
    if parse_result is None:
        parse_result = read_json(work_dir, "parse.json")
    if not survey or not parse_result:
        raise PipelineError("survey.json or parse.json not found", step="fallback")

    failed_files = _collect_failed_files(parse_result, tree_roots)

    if not failed_files:
        print("\nNo parse failures — no fallback headers needed")
        empty_result: dict[str, object] = {
            "step": "fallback",
            "files": [],
        }
        write_json(work_dir, "fallback.json", empty_result)
        return empty_result

    os.makedirs(output_dir, exist_ok=True)

    outputs = []
    for ff in failed_files:
        outputs.append(_emit_fallback_file(ff, survey, output_dir))

    fallback_result: dict[str, object] = {
        "step": "fallback",
        "files": outputs,
        "total": len(outputs),
    }
    write_json(work_dir, "fallback.json", fallback_result)
    print(f"Generated {len(outputs)} fallback file(s)")
    return fallback_result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Step: Generate fallback headers for unparseable files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default=".f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    parser.add_argument("--tree-root", action="append", default=[],
                        help="Root of a source tree (repeatable); a stub keeps "
                             "its source's path below the root containing it")
    args = parser.parse_args()
    run_fallback(args.work_dir, output_dir=args.output_dir, tree_roots=args.tree_root)


def _collect_failed_files(parse_result: dict,
                          tree_roots: list[str] | None = None) -> list:
    """Identify files that failed to parse from parse.json.

    *tree_roots* places each stub by ``_rel_output_path``'s rule; with none the
    stub falls back to the flat answer and lands at the output root.
    """
    failed_files = []
    for f_info in parse_result.get("files", []):
        if f_info.get("status") != "error":
            continue
        src_path = f_info.get("source_path", "")
        failed_files.append({
            "id": f_info.get("id", ""),
            "source_path": src_path,
            "filename": os.path.basename(src_path),
            "rel_base": _rel_output_path(src_path, tree_roots),
            "errors": f_info.get("errors", []),
        })
    return failed_files


def _collect_file_common_blocks(survey: dict, src_filename: str) -> set:
    """COMMON blocks referenced by a file (from the survey data)."""
    common_blocks = set()
    for f_info in survey.get("files", []):
        if os.path.basename(f_info.get("filepath", "")) != src_filename:
            continue
        for cb in f_info.get("common_blocks", []):
            bn = cb.get("block", "")
            if bn:
                common_blocks.add(bn)
        break
    return common_blocks


def _emit_fallback_file(ff: dict, survey: dict, output_dir: str) -> dict:
    """Write one failed file's fallback .h/.cpp; returns the output record."""
    source_path = ff["source_path"]
    src_filename = ff["filename"]
    rel_base = ff["rel_base"]
    func_names = _scan_source(source_path)
    common_blocks = _collect_file_common_blocks(survey, src_filename)
    # Write .h with ABI signatures + COMMON externs.
    hdr_content = _fallback_header(src_filename, func_names,
                                   common_blocks=list(common_blocks))
    hdr_path = os.path.join(output_dir, f"{rel_base}.h")
    os.makedirs(os.path.dirname(hdr_path), exist_ok=True)
    with open(hdr_path, "w") as f:
        f.write(hdr_content)
    # Write .cpp placeholder.
    cpp_content = _fallback_cpp(src_filename, func_names, rel_base=rel_base)
    cpp_path = os.path.join(output_dir, f"{rel_base}.cpp")
    os.makedirs(os.path.dirname(cpp_path), exist_ok=True)
    with open(cpp_path, "w") as f:
        f.write(cpp_content)
    print(f"  Fallback: {src_filename} → {rel_base}.h"
          f" ({len(func_names)} funcs, {len(common_blocks)} common blocks)")
    return {
        "file": cpp_path,
        "header": hdr_path,
        "source_path": source_path,
        "functions": func_names,
        "common_blocks": sorted(common_blocks),
    }


if __name__ == "__main__":
    main()
