#!/usr/bin/env python3
"""
Step 7: PACKAGE — Final output packaging and report generation.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from deepf2c.pipeline_utils import read_json, write_json, setup_logging


def main():
    parser = argparse.ArgumentParser(description="Step 7: Package output")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default="f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step7_package")

    generate_result = read_json(args.work_dir, "generate.json")
    analyze_result = read_json(args.work_dir, "analyze.json")

    # Build report
    report = {
        "version": "0.1.0",
        "timestamp": datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        "config": {},
        "summary": {
            "total_files": len(generate_result.get("outputs", [])),
            "converted": len(generate_result.get("outputs", [])),
            "failed": 0,
            "warnings": len(analyze_result.get("warnings", [])),
        },
        "files": [],
        "common_blocks": analyze_result.get("common_blocks", []),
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
