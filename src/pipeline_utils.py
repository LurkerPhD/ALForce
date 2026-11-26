"""
pipeline_utils.py — Shared utilities for all pipeline steps.

Provides:
- JSON read/write with work_dir management
- File SHA256 hashing
- Logging setup per step
- Step completion checking (for incremental/resume)
- Configuration loading
- PipelineError exception hierarchy for consistent error reporting
"""

import json
import hashlib
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


# ── File I/O constants ─────────────────────────────────────────────

_FILE_READ_BUFFER_SIZE = 8192  # bytes per chunk when hashing files

# In-process live model handoff keyed by normalized work_dir so step2 -> step3
# -> step6 never serialize/deserialize heavy source checkpoints on disk, even
# when external test/index harnesses wrap step3_parse.run_parse.
_LIVE_PREPROC_HANDOFF: Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]] = {}
_LIVE_PARSE_HANDOFF: Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]] = {}


# ── Pipeline Error Hierarchy ───────────────────────────────────────

class PipelineError(Exception):
    """Base exception for all pipeline failures.

    All pipeline steps and the orchestrator MUST raise PipelineError
    (or a subclass) instead of calling sys.exit(). The orchestrator
    catches PipelineError at the top level, logs it, and exits with
    a non-zero code.
    """
    def __init__(self, message: str, step: str = "", code: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.step = step
        self.code = code


class StepError(PipelineError):
    """Raised when a pipeline step fails irrecoverably."""
    pass


class ConfigError(PipelineError):
    """Raised for invalid configuration or missing inputs."""
    pass




# ── JSON I/O ───────────────────────────────────────────────────────

def read_json(work_dir: str, filename: str) -> dict:
    """Read an intermediate JSON file from the work directory."""
    path = Path(work_dir) / filename
    if not path.exists():
        raise PipelineError(f"Missing intermediate file: {path}", step="read_json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(work_dir: str, filename: str, data: dict) -> None:
    """Write an intermediate JSON file to the work directory.

    Compact (no indentation): consumers parse the content, not the layout.
    """
    path = Path(work_dir) / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    # ``ensure_ascii`` is required, not cosmetic: Fortran source is a BYTE
    # stream (the default CHARACTER kind is bytes), so a literal such as
    # ``"þ"`` holds a raw 0xFE byte that the preprocessor preserved through
    # ``errors='surrogateescape'``.  Such a byte is a lone surrogate in the
    # Python string, which the UTF-8 encoder cannot represent; escaping it as
    # ``\udcfe`` keeps the intermediate readable as pure ASCII and makes the
    # round-trip exact, where writing it raw raised or (before
    # surrogateescape) destroyed the byte as U+FFFD — the literal then
    # reached the emitted C++ as a replacement character (measured:
    # gfortran.dg/string_0xfe_0xff_1.f90).
    text = json.dumps(data, ensure_ascii=True, separators=(",", ":"), check_circular=False)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def stash_live_preproc(
    work_dir: str,
    preproc_data: Dict[str, Any],
    models: Dict[str, Tuple[Any, Any]],
) -> None:
    """Store in-memory preproc models for the immediately following parse step."""
    _LIVE_PREPROC_HANDOFF[os.path.abspath(work_dir)] = (preproc_data, models)


def pop_live_preproc(
    work_dir: str,
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Consume and return stashed in-memory preproc models for *work_dir*."""
    return _LIVE_PREPROC_HANDOFF.pop(os.path.abspath(work_dir), None)


def stash_live_parse(
    work_dir: str,
    parse_data: Dict[str, Any],
    programs: Dict[str, Any],
) -> None:
    """Store in-memory SourceProgram objects for the immediately following transpile step."""
    _LIVE_PARSE_HANDOFF[os.path.abspath(work_dir)] = (parse_data, programs)


def pop_live_parse(
    work_dir: str,
) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Consume and return stashed in-memory SourceProgram objects for *work_dir*."""
    return _LIVE_PARSE_HANDOFF.pop(os.path.abspath(work_dir), None)


def clear_live_handoffs(work_dir: str) -> None:
    """Release any unconsumed in-memory handoff state for *work_dir*."""
    key = os.path.abspath(work_dir)
    _LIVE_PREPROC_HANDOFF.pop(key, None)
    _LIVE_PARSE_HANDOFF.pop(key, None)


# ── File Hashing ───────────────────────────────────────────────────

def file_sha256(filepath: str) -> str:
    """Compute SHA256 hash of a file."""
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(_FILE_READ_BUFFER_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


# ── Logging ────────────────────────────────────────────────────────

def setup_logging(work_dir: str, step_name: str) -> None:
    """Configure logging for a pipeline step (stderr only)."""
    logging.basicConfig(
        level=logging.WARNING,
        format="%(asctime)s [%(levelname)s] %(message)s",
        stream=sys.stderr,
    )


# ── Step Completion ────────────────────────────────────────────────

STEP_OUTPUT_FILES = {
    "discover":   "manifest.json",
    "survey":     "survey.json",
    "preproc":    "preproc.json",
    "parse":      "parse.json",
    "fallback":   "fallback.json",
    # step6_transpile actually writes generate.json (audit §2.7 K1 —
    # 'transpile.json' made incremental skip and --status never work).
    "transpile":  "generate.json",
    "package":    "f2c_report.json",
}

STEP_ORDER = ["discover", "survey", "preproc", "parse", "fallback", "transpile", "package"]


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

def is_manifest(config: dict) -> bool:
    """Detect if a loaded JSON config is a manifest.json (only has f/f90 keys)."""
    allowed = {"f", "f90"}
    return set(config.keys()) <= allowed and ("f" in config or "f90" in config)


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


def scan_project(root: str) -> dict:
    """Recursively scan a directory for Fortran source files.
    
    Returns a manifest dict with keys:
    - "f": relative paths to .f/.for/.f77 files
    - "f90": relative paths to .f90/.f95/.f03/.f08 files
    """
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        raise ConfigError(f"Project root not found: {root}")
    
    f_files = []
    f90_files = []
    for root_dir, _, filenames in os.walk(str(root_path)):
        for fn in sorted(filenames):
            fp = os.path.join(root_dir, fn)
            if not is_fortran_file(fp):
                continue
            rel = os.path.relpath(fp, str(root_path))
            ext = os.path.splitext(fn)[1].lower()
            if ext in (".f90", ".f95", ".f03", ".f08"):
                f90_files.append(rel)
            else:
                f_files.append(rel)
    return {"f": f_files, "f90": f90_files}


def load_manifest(path: str, root: str = "") -> list:
    """Load a manifest.json and return a list of absolute file paths."""
    import json
    with open(path) as f:
        manifest = json.load(f)
    paths = []
    root_path = Path(root).resolve() if root else Path(path).parent.resolve()
    for key in ("f", "f90"):
        for rel in manifest.get(key, []):
            abs_path = os.path.join(str(root_path), rel)
            if os.path.isfile(abs_path):
                paths.append(abs_path)
            else:
                print(f"WARNING: file not found: {abs_path}", file=sys.stderr)
    return paths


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


_INT_LITERAL_RE = re.compile(r"^[+-]?\d+$")


def try_int(s: object) -> Optional[int]:
    """Parse ``s`` as a plain integer literal, or return None if symbolic.

    Single shared implementation of the plain-integer parse used across the
    pipeline (index arithmetic, EQUIVALENCE layout, array-extent folding).
    ``bool`` is rejected (it is an ``int`` subclass but never a Fortran
    integer literal); a symbolic string yields None so callers can treat it
    as an unresolved name rather than a silent wrong value.
    """
    if isinstance(s, bool):
        return None
    if isinstance(s, int):
        return s
    if isinstance(s, str) and _INT_LITERAL_RE.match(s.strip()):
        return int(s)
    return None
