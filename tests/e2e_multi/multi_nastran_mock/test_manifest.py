#!/usr/bin/env python3
"""
Validate that pipeline discovers all .f files from nested subdirectories
when passed a directory path (tests multi_nastran_mock/).
"""
import sys
import os
import json
import subprocess
import tempfile
import shutil

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
PROJ_ROOT = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
PIPE_ENV = {**os.environ, "PYTHONPATH": PROJ_ROOT}


def main():
    work_dir = tempfile.mkdtemp(prefix="f2c_nastran_manifest_")
    try:
        # Run pipeline --to-step discover on the TEST_DIR directory
        cmd = [sys.executable, "-m", "alforce.pipeline", "--work-dir", work_dir,
               "--to-step", "discover", "--force", TEST_DIR]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=PIPE_ENV)
        if result.returncode != 0:
            print(f"FAIL: pipeline discover failed: {result.stderr[:200]}", file=sys.stderr)
            sys.exit(1)

        # Check manifest
        with open(os.path.join(work_dir, "manifest.json")) as f:
            manifest = json.load(f)
        discovered = {os.path.basename(f["path"]) for f in manifest.get("files", [])}
        expected = {"main.f", "setup.f", "solver.f", "display.f"}
        missing = expected - discovered
        if missing:
            print(f"FAIL: files not discovered from nested dirs: {missing}", file=sys.stderr)
            sys.exit(1)
        print(f"PASS: all {len(discovered)} files discovered from nested directories")
    except Exception as e:
        print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
