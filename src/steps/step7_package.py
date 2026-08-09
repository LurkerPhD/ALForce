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


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 7: Package output")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default=".f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step7_package")

    generate_result = read_json(args.work_dir, "generate.json")

    # Build report (warnings/common_blocks now tracked in Pass pipeline).
    # The report is diagnostics, not a build input: it is written to the WORK
    # dir only (step-completion tracking).  The output dir keeps only build
    # targets — no report JSON pollutes gen/.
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

    write_json(args.work_dir, "f2c_report.json", report)
    print(f"Packaging complete. Report: {args.work_dir}/f2c_report.json")
    print(f"Output directory: {args.output_dir}/")


if __name__ == "__main__":
    main()
