"""
pipeline_utils.py — Shared utilities for all pipeline steps.

Provides:
- JSON read/write with work_dir management
- File SHA256 hashing
- Logging setup per step
- Step completion checking (for incremental/resume)
- Configuration loading
"""

import json
import hashlib
import logging
import os
import sys
from pathlib import Path
from typing import Any, Optional


# ── JSON I/O ───────────────────────────────────────────────────────

def read_json(work_dir: str, filename: str) -> dict:
    """Read an intermediate JSON file from the work directory."""
    path = Path(work_dir) / filename
    if not path.exists():
        print(f"ERROR: Missing intermediate file: {path}", file=sys.stderr)
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(work_dir: str, filename: str, data: dict):
    """Write an intermediate JSON file to the work directory."""
    path = Path(work_dir) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


# ── File Hashing ───────────────────────────────────────────────────

def file_sha256(filepath: str) -> str:
    """Compute SHA256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


def text_sha256(text: str) -> str:
    """Compute SHA256 hash of a string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── Logging ────────────────────────────────────────────────────────

def setup_logging(work_dir: str, step_name: str):
    """Configure logging for a pipeline step."""
    log_dir = Path(work_dir) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=str(log_dir / f"{step_name}.log"),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    # Also log to stderr
    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.WARNING)
    logging.getLogger().addHandler(console)


# ── Step Completion ────────────────────────────────────────────────

STEP_OUTPUT_FILES = {
    "discover":   "manifest.json",
    "survey":     "survey.json",
    "preproc":    "preproc.json",
    "parse":      "parse.json",
    "analyze":    "analyze.json",
    "transform":  "transform.json",
    "generate":   "generate.json",
    "package":    "f2c_report.json",
}

STEP_ORDER = ["discover", "survey", "preproc", "parse", "analyze", "transform", "generate", "package"]


def check_step_done(step_name: str, work_dir: str) -> bool:
    """Check if a step's output file already exists."""
    output_file = STEP_OUTPUT_FILES.get(step_name)
    if output_file is None:
        return False
    return (Path(work_dir) / output_file).exists()


def get_completed_steps(work_dir: str) -> list:
    """Return list of step names that have been completed."""
    return [s for s in STEP_ORDER if check_step_done(s, work_dir)]


def get_next_step(work_dir: str) -> Optional[str]:
    """Return the first incomplete step name, or None if all done."""
    for s in STEP_ORDER:
        if not check_step_done(s, work_dir):
            return s
    return None


# ── Configuration ──────────────────────────────────────────────────

def load_config(config_path: Optional[str] = None) -> dict:
    """Load a JSON or YAML configuration file."""
    if config_path is None:
        return {}
    path = Path(config_path)
    if not path.exists():
        print(f"WARNING: Config file not found: {config_path}", file=sys.stderr)
        return {}
    with open(path, "r", encoding="utf-8") as f:
        if path.suffix in (".yaml", ".yml"):
            try:
                import yaml
                return yaml.safe_load(f)
            except ImportError:
                print("WARNING: PyYAML not installed, treating as JSON", file=sys.stderr)
                return json.load(f)
        return json.load(f)


# ── File Discovery Helpers ─────────────────────────────────────────

FORTRAN_EXTENSIONS = {".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08", ".ftn", ".F", ".FOR", ".F77", ".F90", ".F95", ".F03", ".F08", ".FTN"}

FREE_FORMAT_EXTENSIONS = {".f90", ".f95", ".f03", ".f08", ".F90", ".F95", ".F03", ".F08"}


def is_fortran_file(filepath: str) -> bool:
    """Check if a file is a Fortran source file."""
    return Path(filepath).suffix in FORTRAN_EXTENSIONS


def is_free_format(filepath: str) -> bool:
    """Check if a Fortran file uses free format."""
    return Path(filepath).suffix in FREE_FORMAT_EXTENSIONS


def collect_fortran_files(paths: list) -> list:
    """Collect all Fortran files from a list of paths (files, dirs, or globs)."""
    import glob as globmod
    files = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            # Recursively search directory
            for root, _, filenames in os.walk(p):
                for fn in filenames:
                    fp = os.path.join(root, fn)
                    if is_fortran_file(fp):
                        files.append(fp)
        elif path.is_file():
            if is_fortran_file(p):
                files.append(str(path))
        elif any(c in p for c in "*?["):
            # Glob pattern
            for fp in globmod.glob(p, recursive=True):
                if os.path.isfile(fp) and is_fortran_file(fp):
                    files.append(fp)
        else:
            # Treat as file path
            if os.path.isfile(p) and is_fortran_file(p):
                files.append(p)

    # Deduplicate
    seen = set()
    unique = []
    for f in files:
        abs_path = os.path.abspath(f)
        if abs_path not in seen:
            seen.add(abs_path)
            unique.append(f)
    return sorted(unique)
