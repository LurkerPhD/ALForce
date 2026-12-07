"""Shared test helpers for unit tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker


def parse_file_entry(
    entry: dict[str, Any],
    include_dirs: Sequence[str] | None = None,
    fc: str = "gfortran",
) -> dict[str, Any]:
    """Run step2_preproc + step3_parse for a pre-constructed file info dict."""
    dirs = list(include_dirs) if include_dirs is not None else []
    pre = _build_preproc_file_record(dict(entry), dirs, fc)
    return _parse_file_worker(pre)


def parse_source_file(
    path: str | Path,
    *,
    include_dirs: Sequence[str] | None = None,
    fc: str = "gfortran",
    flags: dict[str, Any] | None = None,
    file_id: str | None = None,
) -> dict[str, Any]:
    """Run step2_preproc + step3_parse for a single Fortran source file."""
    src_path = Path(path)
    entry: dict[str, Any] = {
        "id": file_id if file_id is not None else src_path.stem,
        "path": str(src_path),
    }
    if flags is not None:
        entry["flags"] = dict(flags)
    dirs = list(include_dirs) if include_dirs is not None else [str(src_path.parent)]
    return parse_file_entry(entry, dirs, fc)
