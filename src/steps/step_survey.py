#!/usr/bin/env python3
"""
Step: SURVEY — Structural survey of Fortran source files (runs after discover).

Scans Fortran source files and extracts:
- Program units (PROGRAM, SUBROUTINE, FUNCTION, MODULE, BLOCK DATA) with params
- COMMON block declarations
- CALL statements (cross-file call dependencies)
- MODULE USE relationships
- BLOCK DATA ownership of COMMON blocks (via BLOCK DATA definitions)

Output: survey.json with structural metadata for the pipeline.
"""
import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
import json
from pathlib import Path
from src.pipeline_utils import read_json, write_json, setup_logging, is_free_format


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
_RE_END        = re.compile(r'^\s*end\b', re.I)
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


def strip_fixed_comment(line: str) -> str:
    """Strip fixed-format comment markers (c/C/* in column 1)."""
    if line and line[0] in ('c', 'C', '*', '!'):
        return ""
    return line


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

    lines = [_clean_line(L, is_free) for L in raw_lines]
    lines = [L for L in lines if L]

    info = {
        "filepath": filepath,
        "filename": os.path.basename(filepath),
        "format": "free" if is_free else "fixed",
        "program_units": [],
        "common_blocks": [],
        "calls": [],
        "uses": [],
        "total_lines": len(raw_lines),
    }

    # Scan for program units using a simple state machine
    in_unit = False
    in_module_with_contains = False  # inside module, after CONTAINS
    unit_type = ""
    unit_name = ""

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # Check for END first
        if _RE_END.match(stripped):
            if in_module_with_contains:
                if _RE_END_MODULE.match(stripped):
                    in_unit = False
                    in_module_with_contains = False
                elif _RE_END_SUB.match(stripped):
                    pass
                else:
                    if unit_type == "module":
                        in_unit = False
                        in_module_with_contains = False
            elif in_unit and _RE_END_SUB.match(stripped):
                in_unit = False
            elif in_unit:
                in_unit = False
            continue

        # Detect CONTAINS inside a module
        if _RE_CONTAINS.match(stripped) and unit_type == "module":
            in_module_with_contains = True
            continue

        # Detect MODULE header
        m = _RE_MODULE_H.match(stripped)
        if m and not in_unit:
            unit_name = m.group(1).lower()
            unit_type = "module"
            info["program_units"].append(_extract_func_info(stripped, "module"))
            in_unit = True
            in_module_with_contains = False
            continue

        # Inside a module's CONTAINS section: check for subprograms
        if in_module_with_contains:
            if _RE_SUBROUTINE.match(stripped):
                info["program_units"].append(_extract_func_info(stripped, "subroutine"))
                in_unit = True
                continue
            if _RE_FUNCTION2.match(stripped) or re.match(r'^\s*function\s+(\w+)\s*\(', stripped, re.I):
                info["program_units"].append(_extract_func_info(stripped, "function"))
                in_unit = True
                continue

        # Not in a module CONTAINS section: detect top-level units
        if not in_unit:
            if _RE_PROGRAM_H.match(stripped):
                info["program_units"].append(_extract_func_info(stripped, "program"))
                in_unit = True
                continue
            if _RE_BLOCK_DATA.match(stripped):
                info["program_units"].append(_extract_func_info(stripped, "block_data"))
                in_unit = True
                continue
            if _RE_SUBROUTINE.match(stripped):
                info["program_units"].append(_extract_func_info(stripped, "subroutine"))
                in_unit = True
                continue
            if _RE_FUNCTION2.match(stripped) or re.match(r'^\s*function\s+(\w+)\s*\(', stripped, re.I):
                info["program_units"].append(_extract_func_info(stripped, "function"))
                in_unit = True
                continue

        # COMMON block (detect inside or outside units)
        m = _RE_COMMON.match(stripped)
        if m:
            block_name = m.group(1).lower() if m.group(1) else ""
            var_part = m.group(2).strip()
            info["common_blocks"].append({
                "block": block_name,
                "vars": var_part,
            })

        # CALL statement
        m = _RE_CALL.match(stripped)
        if m:
            callee = m.group(1).lower()
            info["calls"].append(callee)

        # USE statement
        m = _RE_USE.match(stripped)
        if m:
            mod_name = m.group(1).lower()
            info["uses"].append(mod_name)

    # De-duplicate
    info["calls"] = sorted(set(info["calls"]))
    info["uses"] = sorted(set(info["uses"]))

    return info


def build_survey(files: list) -> dict:
    """Scan multiple files and build cross-file survey."""
    survey = {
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

    all_common: dict = {}       # block_name -> [file_info]
    all_subs = set()
    all_funcs = set()
    all_mods = set()
    all_progs = []
    call_graph = []
    mod_uses = []
    module_definers: dict = {}  # module_name -> file that defines it
    common_block_files: dict = {}  # block_name -> set of files referencing it
    block_data_blocks: set = set()  # block names initialized by BLOCK DATA
    func_signatures: dict = {}  # func_name -> list of {file, params, return_type}

    for fpath in files:
        info = scan_file(fpath)
        survey["files"].append(info)
        filename = os.path.basename(fpath)

        for pu in info["program_units"]:
            t = pu["type"]
            n = pu["name"]
            if t == "subroutine":
                all_subs.add(n)
            elif t == "function":
                all_funcs.add(n)
            elif t == "module":
                all_mods.add(n)
                module_definers[n] = filename
            elif t == "program":
                all_progs.append(n)
            elif t == "block_data":
                # BLOCK DATA owns the COMMON blocks it appears alongside
                pass

            # Collect function signatures
            if t in ("subroutine", "function"):
                sig = {"file": filename, "params": pu.get("params", []),
                       "return_type": pu.get("return_type", "")}
                if n not in func_signatures:
                    func_signatures[n] = []
                func_signatures[n].append(sig)

        for cb in info["common_blocks"]:
            bn = cb["block"]
            if bn not in all_common:
                all_common[bn] = []
            all_common[bn].append({
                "file": filename,
                "vars": cb["vars"],
            })
            if bn not in common_block_files:
                common_block_files[bn] = set()
            common_block_files[bn].add(filename)

        for callee in info["calls"]:
            call_graph.append({
                "caller_file": filename,
                "callee": callee,
            })

        for mod_name in info["uses"]:
            mod_uses.append({
                "user_file": filename,
                "module": mod_name,
            })

    # Build COMMON block topology
    common_topology = {}
    for bn, file_infos in all_common.items():
        files_with_block = sorted(set(fi["file"] for fi in file_infos))
        common_topology[bn] = {
            "files": files_with_block,
            "count": len(files_with_block),
        }

    # Build module relations
    module_users: dict = {}
    for mu in mod_uses:
        mod_name = mu["module"]
        if mod_name not in module_users:
            module_users[mod_name] = []
        module_users[mod_name].append(mu["user_file"])

    module_relations = {}
    for mod_name in all_mods:
        module_relations[mod_name] = {
            "definer": module_definers.get(mod_name, ""),
            "users": sorted(set(module_users.get(mod_name, []))),
        }

    # Convert sets to sorted lists for JSON
    survey["cross_file"]["all_common_blocks"] = all_common
    survey["cross_file"]["all_subroutines"] = sorted(all_subs)
    survey["cross_file"]["all_functions"] = sorted(all_funcs)
    survey["cross_file"]["all_modules"] = sorted(all_mods)
    survey["cross_file"]["all_programs"] = all_progs
    survey["cross_file"]["call_graph"] = call_graph
    survey["cross_file"]["module_uses"] = mod_uses
    survey["cross_file"]["module_definers"] = module_definers
    survey["cross_file"]["common_topology"] = common_topology
    survey["cross_file"]["module_relations"] = module_relations
    survey["cross_file"]["function_signatures"] = func_signatures

    return survey


def main():
    parser = argparse.ArgumentParser(description="Step 0: Survey Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--paths", nargs="*", default=[], help="Input paths")
    parser.add_argument("--config", default=None, help="JSON config file path")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step0_survey")

    # Load manifest from discover step
    manifest = read_json(args.work_dir, "manifest.json")
    if not manifest:
        print("No manifest.json found — no files to survey", file=sys.stderr)
        sys.exit(1)

    files = [f["abs_path"] for f in manifest.get("files", [])]
    if not files:
        print("No files in manifest", file=sys.stderr)
        sys.exit(1)

    survey = build_survey(files)
    write_json(args.work_dir, "survey.json", survey)
    total_pu = sum(len(f["program_units"]) for f in survey["files"])
    print(f"Surveyed {len(files)} file(s), {total_pu} program unit(s)")


if __name__ == "__main__":
    main()
