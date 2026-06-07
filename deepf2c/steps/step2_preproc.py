#!/usr/bin/env python3
"""
Step 2: PREPROCESS — Fortran source preprocessing.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from deepf2c.pipeline_utils import read_json, write_json, setup_logging, text_sha256


def preprocess_file(filepath: str) -> dict:
    """Preprocess a single Fortran file."""
    with open(filepath, "r", encoding="utf-8", errors="replace") as f:
        raw_text = f.read()

    # Basic preprocessing:
    # 1. Normalize line endings
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")

    # 2. Detect encoding (simplified: assume utf-8 or ascii)
    encoding = "ascii"
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        encoding = "utf-8"

    # 3. Record includes (simplified: just note INCLUDE lines)
    includes = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.upper().startswith("INCLUDE "):
            # Extract filename
            parts = stripped.split("'")
            if len(parts) >= 3:
                includes.append(parts[1])

    # 4. Generate line map (1:1 for now, will change with INCLUDE expansion)
    line_map = []
    for i, line in enumerate(text.split("\n"), 1):
        line_map.append({
            "output_line": i,
            "source_file": filepath,
            "source_line": i,
        })

    return {
        "preprocessed_text": text,
        "includes": includes,
        "line_map": line_map,
        "encoding": encoding,
        "warnings": [],
    }


def main():
    parser = argparse.ArgumentParser(description="Step 2: Preprocess Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step2_preproc")

    # Read manifest
    manifest = read_json(args.work_dir, "manifest.json")

    # Process each file
    preproc = {
        "step": "preproc",
        "files": [],
    }

    for finfo in manifest["files"]:
        filepath = finfo["path"]
        if not os.path.exists(filepath):
            print(f"WARNING: File not found: {filepath}", file=sys.stderr)
            continue

        result = preprocess_file(filepath)
        result["id"] = finfo["id"]
        result["source_path"] = filepath
        preproc["files"].append(result)

    write_json(args.work_dir, "preproc.json", preproc)
    print(f"Preprocessed {len(preproc['files'])} file(s)")


if __name__ == "__main__":
    main()
