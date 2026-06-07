#!/usr/bin/env python3
"""
Step 5: TRANSFORM — Fortran AST to C++ AST transformation.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from deepf2c.pipeline_utils import read_json, write_json, setup_logging


def main():
    parser = argparse.ArgumentParser(description="Step 5: Transform Fortran AST to C++ AST")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step5_transform")

    parse_result = read_json(args.work_dir, "parse.json")
    analyze_result = read_json(args.work_dir, "analyze.json")

    # For now, transform is a pass-through: the code generator works
    # directly from parse + analyze results.
    transform_result = {
        "step": "transform",
        "files": [],
    }

    for finfo in parse_result["files"]:
        if finfo["status"] != "ok":
            continue
        transform_result["files"].append({
            "id": finfo["id"],
            "source_path": finfo.get("source_path", ""),
            "status": "ok",
        })

    write_json(args.work_dir, "transform.json", transform_result)
    print(f"Transformed {len(transform_result['files'])} file(s)")


if __name__ == "__main__":
    main()
