#!/usr/bin/env python3
"""
Step 2: PREPROCESS — Fortran source preprocessing.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
from __future__ import annotations

import os
import sys

import argparse
from typing import Any, Dict, List, Optional, Tuple
from alforce.pipeline_utils import (
    read_json, write_json, setup_logging, stash_live_preproc,
)
from alforce.compile_commands import FileCompileFlags
from alforce.hir.source_event_builder import (
    source_event_bundle_to_data,
    source_token_dag_to_data,
)
from alforce.hir.source_normalization import _is_fixed_format
from alforce.parser.source_parse import build_source_models as _build_source_models_impl


def run_preproc(
    work_dir: str,
    include_dirs: Optional[List[str]] = None,
    fc: str = "gfortran",
    force: bool = False,
    live_models_out: Optional[Dict[str, Tuple[Any, Any]]] = None,
    defer_models: bool = False,
) -> Dict[str, Any]:
    """Preprocess all discovered files and hand off live models in memory.

    Heavy source checkpoints are no longer persisted to disk; ``preproc.json``
    records only lightweight file metadata.
    """
    setup_logging(work_dir, "step2_preproc")

    manifest = read_json(work_dir, "manifest.json")
    manifest_files = manifest["files"]
    resolved_inc = list(include_dirs or [])
    preproc: Dict[str, Any] = {
        "step": "preproc",
        "include_dirs": resolved_inc,
        "fc": fc,
        "files": [],
    }
    models: Dict[str, Tuple[Any, Any]] = {}

    for finfo in manifest_files:
        filepath = finfo["path"]
        if not os.path.exists(filepath):
            print(f"WARNING: File not found: {filepath}", file=sys.stderr)
            continue

        if defer_models:
            flags = FileCompileFlags.from_dict(finfo.get("flags", {}))
            is_fixed = flags.fixed_format if flags.fixed_format is not None else _is_fixed_format(str(filepath))
            entry: Dict[str, Any] = {
                "id": finfo["id"],
                "source_path": str(filepath),
                "flags": finfo.get("flags", {}),
                "format": "free" if not is_fixed else "fixed",
            }
            if finfo.get("external_macro_candidate_sets"):
                entry["external_macro_candidate_sets"] = finfo["external_macro_candidate_sets"]
            preproc["files"].append(entry)
            continue

        bundle_obj, dag_obj, is_free = _resolve_and_build_models(
            finfo, resolved_inc, fc)
        fid = str(finfo["id"])
        models[fid] = (bundle_obj, dag_obj)
        if live_models_out is not None:
            live_models_out[fid] = (bundle_obj, dag_obj)
        preproc["files"].append({
            "id": finfo["id"],
            "source_path": str(filepath),
            "flags": finfo.get("flags", {}),
            "format": "free" if is_free else "fixed",
        })

    write_json(work_dir, "preproc.json", preproc)
    stash_live_preproc(work_dir, preproc, models)
    print(f"Preprocessed {len(preproc['files'])} file(s)")
    return preproc


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 2: Preprocess Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--include-dir", action="append", default=[],
                        help="Additional directory to search for INCLUDE files (may be repeated)")
    parser.add_argument("--fc", default="gfortran",
                        help="Fortran compiler (gfortran: keep column-72 padding; ifort: strip)")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()
    run_preproc(args.work_dir, include_dirs=list(args.include_dir), fc=args.fc, force=args.force)


def _resolve_and_build_models(
    finfo: Dict[str, Any], include_dirs: List[str], default_fc: str,
) -> Tuple[Any, Any, bool]:
    """Resolve per-file flags/includes and build the live bundle, DAG and format flag."""
    filepath = str(finfo["path"])
    flags = FileCompileFlags.from_dict(finfo.get("flags", {}))
    resolved_include_dirs = list(include_dirs)
    for directory in flags.include_dirs:
        if directory not in resolved_include_dirs:
            resolved_include_dirs.append(directory)
    fc = flags.compiler if finfo.get("flags") else default_fc
    return _build_source_models(
        filepath, resolved_include_dirs, fc=fc,
        fixed_format=flags.fixed_format, active_operations=tuple(flags.defines),
        cpp=flags.cpp,
        candidate_records=finfo.get("external_macro_candidate_sets", []))


def _build_preproc_file_record(
    finfo: Dict[str, Any], include_dirs: List[str], default_fc: str,
    *, live_models_out: Optional[Dict[str, Tuple[Any, Any]]] = None,
) -> Dict[str, Any]:
    """Construct the default step-2 record only from raw source inputs."""
    filepath = str(finfo["path"])
    bundle_obj, dag_obj, is_free = _resolve_and_build_models(
        finfo, include_dirs, default_fc)
    if live_models_out is not None:
        live_models_out[str(finfo["id"])] = (bundle_obj, dag_obj)
    return {
        "id": finfo["id"],
        "source_path": filepath,
        "flags": finfo.get("flags", {}),
        "format": "free" if is_free else "fixed",
        "source_token_dag": source_token_dag_to_data(dag_obj),
    }


def _build_source_token_dag_data(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
) -> Dict[str, object]:
    """Build just the token DAG for callers that need the narrow artifact."""
    _bundle, dag = _build_source_models_data(
        filepath, include_dirs, fc=fc, fixed_format=fixed_format,
        candidate_records=candidate_records)
    return dag


def _build_source_models(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
    active_operations: Tuple[str, ...] = (),
    cpp: Optional[bool] = None,
) -> Tuple[Any, Any, bool]:
    """Delegate source-model building while forwarding monkeypatched ``open``."""
    return _build_source_models_impl(
        filepath,
        include_dirs,
        fc=fc,
        fixed_format=fixed_format,
        candidate_records=candidate_records,
        active_operations=active_operations,
        cpp=cpp,
        open_fn=globals().get("open"),
    )


def _build_source_models_data(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
) -> Tuple[Dict[str, object], Dict[str, object]]:
    """Build the guarded source token DAG from raw source and manifest inputs."""
    bundle, dag, _is_free = _build_source_models(
        filepath, include_dirs, fc=fc, fixed_format=fixed_format,
        candidate_records=candidate_records)
    return source_event_bundle_to_data(bundle), source_token_dag_to_data(dag)


if __name__ == "__main__":
    main()
