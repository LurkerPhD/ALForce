#!/usr/bin/env python3
"""
Step 7: PACKAGE — Final output packaging and report generation.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import argparse
from datetime import datetime, timezone
from alforce.pipeline_utils import read_json, write_json, setup_logging


def run_package(
    work_dir: str,
    output_dir: str = ".f2c_output",
    force: bool = False,
) -> dict:
    """Generate final f2c_report.json package summary."""
    del force
    setup_logging(work_dir, "step7_package")

    generate_result = read_json(work_dir, "generate.json")

    report = {
        "version": "0.1.0",
        "timestamp": datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        "config": {},
        "summary": {
            "total_files": len(generate_result.get("files", [])),
            "converted": len(generate_result.get("files", [])),
            "failed": 0,
            "warnings": 0,
        },
        "files": [],
        "common_blocks": [],
    }

    write_json(work_dir, "f2c_report.json", report)
    print(f"Packaging complete. Report: {work_dir}/f2c_report.json")
    print(f"Output directory: {output_dir}/")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 7: Package output")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default=".f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    run_package(args.work_dir, output_dir=args.output_dir, force=args.force)


if __name__ == "__main__":
    main()
