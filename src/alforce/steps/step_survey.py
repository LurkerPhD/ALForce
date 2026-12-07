#!/usr/bin/env python3
"""
Step: SURVEY — Structural survey of Fortran source files (runs after discover).

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import os
import re

import argparse
from typing import Any, Dict, List, Optional, Set, Tuple
from alforce.pipeline_utils import read_json, write_json, setup_logging, is_free_format, PipelineError


# ── Helper: extract params from paren content ────────────────
def _parse_params(paren_content: str) -> list:
    """Split (a, b, c) into ['a','b','c'], handling nesting."""
    if not paren_content:
        return []
    params = []
    depth = 0
    current = ""
    for ch in paren_content:
        if ch == ',' and depth == 0:
            if current.strip():
                params.append(current.strip().split("=")[0].strip())
            current = ""
        else:
            if ch in ('(', '{', '['):
                depth += 1
            elif ch in (')', '}', ']'):
                depth -= 1
            current += ch
    if current.strip():
        params.append(current.strip().split("=")[0].strip())
    return params


# ── Regex patterns for Fortran structural elements ────────────

# Program-unit headers: case-insensitive, fixed/free format
_RE_PROGRAM    = re.compile(r'^\s*(?:program|subroutine|function|module|block\s*data)\b', re.I)
_RE_END        = re.compile(
    r'^\s*end\b(?!\s*(?:do|if|select|where|forall|interface|type|block)\b)', re.I)
_RE_SUBROUTINE = re.compile(r'^\s*subroutine\s+(\w+)', re.I)
_RE_FUNCTION   = re.compile(r'^\s*(?:.*?function\s+)?(\w+)\s*\(', re.I)
_RE_FUNCTION2  = re.compile(
    r'^\s*(?:integer|real|double\s*precision|complex|logical|character)'
    r'(?:\s*\*?\s*\d+)?\s+function\s+(\w+)\s*\(', re.I)
_RE_PROGRAM_H  = re.compile(r'^\s*program\s+(\w+)', re.I)
_RE_MODULE_H   = re.compile(r'^\s*module\s+(\w+)', re.I)
_RE_BLOCK_DATA = re.compile(r'^\s*block\s*data\s+(\w+)', re.I)

# COMMON block
_RE_COMMON     = re.compile(
    r'^\s*common\s*/?\s*(\w*)\s*/\s*(.*?)$', re.I)

# CALL statement
_RE_CALL       = re.compile(r'^\s*call\s+(\w+)', re.I)

# USE statement
_RE_USE        = re.compile(r'^\s*use\s+(\w+)', re.I)

# Comment/blank line detection
_RE_COMMENT    = re.compile(r'^\s*[!cC*]|^\s*$')
_RE_CONTAINS   = re.compile(r'^\s*contains\b', re.I)
_RE_END_MODULE = re.compile(r'^\s*end\s*module\b', re.I)
_RE_END_SUB    = re.compile(r'^\s*end\s*(?:subroutine|function)\b', re.I)


def _clean_line(line: str, is_free: bool) -> str:
    """Remove Fortran comments and fixed-format column prefixes."""
    s = line.rstrip()
    if is_free:
        in_str = False
        result = []
        for ch in s:
            if ch == "'":
                in_str = not in_str
            if ch == '!' and not in_str:
                break
            result.append(ch)
        return "".join(result).strip()
    else:
        if not s or s[0] in ('c', 'C', '*', '!'):
            return ""
        if len(s) >= 7:
            code = s[6:]
        else:
            code = ""
        in_str = False
        result = []
        for ch in code:
            if ch == "'":
                in_str = not in_str
            if ch == '!' and not in_str:
                break
            result.append(ch)
        return "".join(result).strip()


def _extract_func_info(stripped: str, ptype: str) -> dict:
    """Extract func/sub info: name, params, return_type from a cleaned program-unit line."""
    entry = {"type": ptype, "line": stripped, "params": [], "return_type": ""}
    if ptype in ("subroutine",):
        m = _RE_SUBROUTINE.match(stripped)
        if m:
            entry["name"] = m.group(1).lower()
            rest = stripped[m.end():].strip().lstrip("(")
            entry["params"] = _parse_params(rest.rstrip(")"))
        return entry
    elif ptype == "function":
        m = _RE_FUNCTION2.match(stripped)
        if m:
            entry["name"] = m.group(1).lower()
            entry["return_type"] = stripped.split("function")[0].strip() if "function" in stripped.lower() else ""
            rest = stripped[m.end():].strip().lstrip("(")
            entry["params"] = _parse_params(rest.rstrip(")"))
            return entry
        _fm = re.match(r'^\s*function\s+(\w+)\s*\(', stripped, re.I)
        if _fm:
            entry["name"] = _fm.group(1).lower()
            rest = stripped[_fm.end():].strip().lstrip("(")
            entry["params"] = _parse_params(rest.rstrip(")"))
        return entry
    elif ptype in ("module", "program", "block_data"):
        for pat, key in [(_RE_MODULE_H, "module"), (_RE_PROGRAM_H, "program"),
                         (_RE_BLOCK_DATA, "block_data")]:
            m = pat.match(stripped)
            if m:
                entry["name"] = m.group(1).lower()
                break
        return entry
    return entry


def scan_file(filepath: str) -> dict:
    """Scan a single Fortran file for structural elements."""
    with open(filepath, 'r', errors='replace') as f:
        raw_lines = f.readlines()

    is_free = is_free_format(filepath)
    lines = _preprocess_lines(raw_lines, is_free)
    info = _new_file_scan_info(filepath, raw_lines, is_free)

    # Scan for program units using a simple state machine
    in_unit = False
    in_module_with_contains = False  # inside module, after CONTAINS
    unit_type = ""

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # Check for END first
        if _RE_END.match(stripped):
            in_unit, in_module_with_contains = _scan_end_line(
                stripped, in_unit, in_module_with_contains, unit_type)
            continue

        # Detect CONTAINS inside a module
        if _RE_CONTAINS.match(stripped) and unit_type == "module":
            in_module_with_contains = True
            continue

        hdr = _scan_unit_header(stripped, in_unit, in_module_with_contains, info)
        if hdr is not None:
            in_unit, in_module_with_contains = hdr[0], hdr[1]
            if hdr[2]:
                unit_type = hdr[2]
            continue

        _record_stmt_patterns(stripped, info)

    # De-duplicate
    info["calls"] = sorted(set(info["calls"]))
    info["uses"] = sorted(set(info["uses"]))

    return info


def _preprocess_lines(raw_lines: List[str], is_free: bool) -> List[str]:
    """Clean and drop empty lines for structural scanning."""
    lines = [_clean_line(L, is_free) for L in raw_lines]
    return [L for L in lines if L]


def _new_file_scan_info(filepath: str, raw_lines: List[str],
                        is_free: bool) -> Dict[str, Any]:
    """Build the per-file scan result dict."""
    return {
        "filepath": filepath,
        "filename": os.path.basename(filepath),
        "format": "free" if is_free else "fixed",
        "program_units": [],
        "common_blocks": [],
        "calls": [],
        "uses": [],
        "total_lines": len(raw_lines),
    }


def _scan_unit_header(stripped: str, in_unit: bool,
                      in_module_with_contains: bool, info: Dict[str, Any]
                      ) -> Optional[Tuple[bool, bool, str]]:
    """Detect MODULE / program-unit headers.

    Returns ``(in_unit, in_contains, unit_type)`` or None.  Only MODULE sets
    a non-empty *unit_type* (needed for CONTAINS detection).
    """
    m = _RE_MODULE_H.match(stripped)
    if m and not in_unit:
        info["program_units"].append(_extract_func_info(stripped, "module"))
        return True, False, "module"
    if in_module_with_contains:
        ut = _match_unit_header(stripped, allow_program=False)
        if ut:
            info["program_units"].append(_extract_func_info(stripped, ut))
            return True, True, ""
        return None
    if not in_unit:
        ut = _match_unit_header(stripped)
        if ut:
            info["program_units"].append(_extract_func_info(stripped, ut))
            return True, in_module_with_contains, ""
    return None


def _scan_end_line(stripped: str, in_unit: bool,
                   in_module_with_contains: bool, unit_type: str
                   ) -> Tuple[bool, bool]:
    """Apply END-statement state transitions; returns (in_unit, in_contains)."""
    if in_module_with_contains:
        if _RE_END_MODULE.match(stripped):
            return False, False
        if _RE_END_SUB.match(stripped):
            return in_unit, True  # nested subprogram END inside CONTAINS
        if unit_type == "module":
            return False, False
        return in_unit, True
    if in_unit:
        return False, False
    return in_unit, in_module_with_contains


def _match_unit_header(stripped: str,
                       allow_program: bool = True) -> Optional[str]:
    """Return the unit-type string if *stripped* starts a unit header."""
    if _RE_SUBROUTINE.match(stripped):
        return "subroutine"
    if _RE_FUNCTION2.match(stripped) \
            or re.match(r'^\s*function\s+(\w+)\s*\(', stripped, re.I):
        return "function"
    if not allow_program:
        return None
    if _RE_PROGRAM_H.match(stripped):
        return "program"
    if _RE_BLOCK_DATA.match(stripped):
        return "block_data"
    return None


def _record_stmt_patterns(stripped: str, info: Dict[str, Any]) -> None:
    """Record COMMON / CALL / USE patterns from a line."""
    m = _RE_COMMON.match(stripped)
    if m:
        block_name = m.group(1).lower() if m.group(1) else ""
        info["common_blocks"].append({
            "block": block_name,
            "vars": m.group(2).strip(),
        })
    m = _RE_CALL.match(stripped)
    if m:
        info["calls"].append(m.group(1).lower())
    m = _RE_USE.match(stripped)
    if m:
        info["uses"].append(m.group(1).lower())


def build_survey(files: list) -> Dict[str, Any]:
    """Scan multiple files and build cross-file survey.

    The return type is stated because the body MUTATES the accumulator's
    entries through this dict: without it mypy infers the literal's value
    types from its first assignments and narrows ``survey["cross_file"]``
    (whose initial values are ``[]``) to ``Collection[str]`` — an immutable
    ABC, so ``.append`` and ``[...] = `` both fail against a literal that is
    in fact a fresh mutable dict.
    """
    survey: Dict[str, Any] = {
        "step": "survey",
        "version": "0.1.0",
        "files": [],
        "cross_file": {
            "all_common_blocks": {},
            "all_subroutines": [],
            "all_functions": [],
            "all_modules": [],
            "all_programs": [],
            "call_graph": [],
            "module_uses": [],
            "module_definers": {},
            "common_topology": {},
            "function_signatures": {},
        },
    }

    acc = _new_survey_accumulator()

    for fpath in files:
        info = scan_file(fpath)
        survey["files"].append(info)
        _accumulate_file_survey(info, os.path.basename(fpath), acc)

    # Build COMMON block topology
    common_topology = _build_common_topology(acc["all_common"])
    module_relations = _build_module_relations(
        acc["all_mods"], acc["module_definers"], acc["mod_uses"])

    # Convert sets to sorted lists for JSON
    survey["cross_file"]["all_common_blocks"] = acc["all_common"]
    survey["cross_file"]["all_subroutines"] = sorted(acc["all_subs"])
    survey["cross_file"]["all_functions"] = sorted(acc["all_funcs"])
    survey["cross_file"]["all_modules"] = sorted(acc["all_mods"])
    survey["cross_file"]["all_programs"] = acc["all_progs"]
    survey["cross_file"]["call_graph"] = acc["call_graph"]
    survey["cross_file"]["module_uses"] = acc["mod_uses"]
    survey["cross_file"]["module_definers"] = acc["module_definers"]
    survey["cross_file"]["common_topology"] = common_topology
    survey["cross_file"]["module_relations"] = module_relations
    survey["cross_file"]["function_signatures"] = acc["func_signatures"]

    return survey


def _new_survey_accumulator() -> Dict[str, Any]:
    """Fresh cross-file survey accumulator state.

    ``Any`` per value: the accumulator is a heterogeneous bag of dicts (by
    block name), sets (by unit name), and lists (in scan order).  Annotating
    the values is what makes ``acc["all_subs"].add(...)`` readable as a set
    operation instead of an attribute error on ``Collection[str]`` — the
    inference mypy makes for an un-annotated literal whose values disagree.
    """
    return {
        "all_common": {},          # block_name -> [file_info]
        "all_subs": set(),
        "all_funcs": set(),
        "all_mods": set(),
        "all_progs": [],
        "call_graph": [],
        "mod_uses": [],
        "module_definers": {},     # module_name -> defining file
        "common_block_files": {},  # block_name -> set of files
        "func_signatures": {},     # func_name -> [{file, params, return_type}]
    }


def _accumulate_file_survey(info: Dict[str, Any], filename: str,
                            acc: Dict[str, Any]) -> None:
    """Accumulate one file's scan results into the cross-file survey state."""
    for pu in info["program_units"]:
        t = pu["type"]
        n = pu["name"]
        if t == "subroutine":
            acc["all_subs"].add(n)
        elif t == "function":
            acc["all_funcs"].add(n)
        elif t == "module":
            acc["all_mods"].add(n)
            acc["module_definers"][n] = filename
        elif t == "program":
            acc["all_progs"].append(n)
        # block_data: owns the COMMON blocks it appears alongside — no-op here.
        if t in ("subroutine", "function"):
            acc["func_signatures"].setdefault(n, []).append({
                "file": filename,
                "params": pu.get("params", []),
                "return_type": pu.get("return_type", ""),
            })
    for cb in info["common_blocks"]:
        bn = cb["block"]
        acc["all_common"].setdefault(bn, []).append({
            "file": filename,
            "vars": cb["vars"],
        })
        acc["common_block_files"].setdefault(bn, set()).add(filename)
    for callee in info["calls"]:
        acc["call_graph"].append({
            "caller_file": filename,
            "callee": callee,
        })
    for mod_name in info["uses"]:
        acc["mod_uses"].append({
            "user_file": filename,
            "module": mod_name,
        })


def _build_common_topology(all_common: Dict[str, Any]) -> Dict[str, Any]:
    """Build COMMON block → {files, count} topology."""
    common_topology = {}
    for bn, file_infos in all_common.items():
        files_with_block = sorted(set(fi["file"] for fi in file_infos))
        common_topology[bn] = {
            "files": files_with_block,
            "count": len(files_with_block),
        }
    return common_topology


def _build_module_relations(all_mods: Set[str], module_definers: Dict[str, str],
                            mod_uses: List[Dict[str, str]]
                            ) -> Dict[str, Any]:
    """Build module → {definer, users} relations."""
    module_users: dict = {}
    for mu in mod_uses:
        module_users.setdefault(mu["module"], []).append(mu["user_file"])
    module_relations = {}
    for mod_name in all_mods:
        module_relations[mod_name] = {
            "definer": module_definers.get(mod_name, ""),
            "users": sorted(set(module_users.get(mod_name, []))),
        }
    return module_relations


def run_survey(
    work_dir: str,
    paths: Optional[List[str]] = None,
    config_path: Optional[str] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Survey all discovered Fortran files and write survey.json."""
    del paths, config_path, force
    setup_logging(work_dir, "step0_survey")

    manifest = read_json(work_dir, "manifest.json")
    if not manifest:
        raise PipelineError("No manifest.json found — no files to survey", step="survey")

    files = [f["abs_path"] for f in manifest.get("files", [])]
    if not files:
        raise PipelineError("No files in manifest", step="survey")

    survey = build_survey(files)
    write_json(work_dir, "survey.json", survey)
    total_pu = sum(len(f["program_units"]) for f in survey["files"])
    print(f"Surveyed {len(files)} file(s), {total_pu} program unit(s)")
    return survey


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 0: Survey Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--paths", nargs="*", default=[], help="Input paths")
    parser.add_argument("--config", default=None, help="JSON config file path")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    run_survey(args.work_dir, paths=args.paths, config_path=args.config, force=args.force)


if __name__ == "__main__":
    main()
