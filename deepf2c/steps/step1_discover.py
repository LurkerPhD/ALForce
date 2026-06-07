#!/usr/bin/env python3
"""
Step 1: DISCOVER — File discovery and manifest generation.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from pathlib import Path
from deepf2c.pipeline_utils import (
    read_json, write_json, setup_logging,
    collect_fortran_files, is_free_format, file_sha256
)


def main():
    parser = argparse.ArgumentParser(description="Step 1: Discover Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--paths", nargs="*", default=[], help="Input paths")
    parser.add_argument("--config", default=None, help="JSON config file path")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step1_discover")

    # Load config if provided
    config = {}
    if args.config:
        with open(args.config, "r") as f:
            import json
            config = json.load(f)

    # Determine input paths
    paths = args.paths if args.paths else config.get("paths_input", [])
    if not paths and "f" in config:
        # JSON config with "f" key
        paths = config["f"]

    if not paths:
        print("ERROR: No input paths specified", file=sys.stderr)
        sys.exit(1)

    # Discover files
    files = collect_fortran_files(paths)

    # Build manifest
    manifest = {
        "step": "discover",
        "version": "0.1.0",
        "config": {
            "paths_input": paths,
            "json_config_file": args.config,
        },
        "files": [],
        "total_count": len(files),
        "skipped": [],
    }

    for i, fpath in enumerate(files):
        fid = f"f{i+1:03d}"
        manifest["files"].append({
            "id": fid,
            "path": fpath,
            "abs_path": os.path.abspath(fpath),
            "format": "free" if is_free_format(fpath) else "fixed",
            "size_bytes": os.path.getsize(fpath),
            "sha256": file_sha256(fpath),
        })

    write_json(args.work_dir, "manifest.json", manifest)
    print(f"Discovered {len(files)} Fortran file(s)")


if __name__ == "__main__":
    main()
