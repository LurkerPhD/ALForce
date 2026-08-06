#!/usr/bin/env python3
"""
Step 7: PACKAGE — Final output packaging and report generation.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import sys, os

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from src.pipeline_utils import read_json, write_json, setup_logging


def main():
    parser = argparse.ArgumentParser(description="Step 7: Package output")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default=".f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step7_package")

    generate_result = read_json(args.work_dir, "generate.json")
    parse_result = read_json(args.work_dir, "parse.json")
    manifest = read_json(args.work_dir, "manifest.json")

    # Build a path lookup: abs_path -> relative path from project root
    project_root = os.getcwd()
    path_map = {}
    for entry in manifest.get("files", []):
        ap = entry.get("abs_path", "") or entry.get("path", "")
        rp = entry.get("path", "")
        # Ensure rp is relative (manifest may store absolute paths)
        if ap.startswith("/"):
            try:
                rp = os.path.relpath(ap, project_root)
            except ValueError:
                pass
        if ap:
            path_map[ap] = rp

    # Collect successfully parsed file paths
    success_paths = []
    for entry in parse_result.get("files", []):
        if entry.get("status") == "ok":
            src = entry.get("source_path", "")
            rel = path_map.get(src, src)
            success_paths.append(rel)
    success_paths.sort()

    # Write success manifest to output dir
    success_manifest = {"f": success_paths}
    os.makedirs(args.output_dir, exist_ok=True)
    success_path = os.path.join(args.output_dir, "success_manifest.json")
    with open(success_path, "w") as f:
        json.dump(success_manifest, f, indent=2)
    print(f"Success manifest: {success_path} ({len(success_paths)} files)")

    # Build report (warnings/common_blocks now tracked in Pass pipeline)
    report = {
        "version": "0.1.0",
        "timestamp": datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        "config": {},
        "summary": {
            # step6_transpile writes {"files": [...], "shared": ...} to
            # generate.json (audit §2.7 K1 — 'outputs' never existed, so
            # total_files/converted were always 0).
            "total_files": len(generate_result.get("files", [])),
            "converted": len(generate_result.get("files", [])),
            "failed": 0,
            "warnings": 0,
        },
        "files": [],
        "common_blocks": [],
    }

    # Write report to output dir
    os.makedirs(args.output_dir, exist_ok=True)
    report_path = os.path.join(args.output_dir, "f2c_report.json")
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2)

    write_json(args.work_dir, "f2c_report.json", report)
    print(f"Packaging complete. Report: {report_path}")
    print(f"Output directory: {args.output_dir}/")


if __name__ == "__main__":
    main()
