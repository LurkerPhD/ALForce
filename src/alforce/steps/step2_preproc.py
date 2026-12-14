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
from alforce.hir.source_normalization import _is_fixed_format
from alforce.hir.guards import GuardArena
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    external_macro_candidates_from_operation_sets,
    source_event_bundle_to_data,
    source_token_dag_to_data,
    token_dag_from_source_bundle,
)
from alforce.hir.semantic_values import FileID, SourceID
from alforce.hir.source_model import MacroCandidateSourceKind


def _extract_quoted_filename(text: str) -> Optional[str]:
    """Extract the quoted file name from an include directive's tail.

    Handles both single and double quotes (``'file'`` / ``"file"``).
    """
    for q in ("'", '"'):
        if q in text:
            parts = text.split(q)
            if len(parts) >= 3:
                return parts[1]
    return None


def _parse_include_line(line: str) -> Optional[Tuple[str, bool]]:
    """Parse an INCLUDE / #include directive line.

    Returns ``(filename, search_source_dir)`` or None when the line is
    not an include directive.  ``search_source_dir`` is True for the
    Fortran ``INCLUDE 'file'`` statement and the cpp quoted
    ``#include "file"`` form (search the source file's directory first,
    then the include dirs); False for the cpp angle-bracket
    ``#include <file>`` form (include dirs only, mirroring the C
    preprocessor).  ``#include`` must be expanded at preprocessing time
    because the included file holds Fortran code — passing it through to
    the generated C++ (as the other ``#`` directives are) would make g++
    compile Fortran syntax and duplicate MAIN__/main units.
    """
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.upper().startswith("INCLUDE "):
        # Fortran INCLUDE statement: file name is a quoted character
        # constant (single or double quotes).
        fname = _extract_quoted_filename(stripped[8:].strip())
        return (fname, True) if fname else None
    if stripped.startswith("#"):
        # C preprocessor directive — only the #include form is expanded
        # here; #ifdef/#define/... stay verbatim for the C++ compiler.
        rest = stripped[1:].lstrip()
        if not rest.upper().startswith("INCLUDE"):
            return None
        rest = rest[len("INCLUDE"):].strip()
        if not rest:
            return None
        if rest.startswith("<"):
            end = rest.find(">")
            if end <= 0:
                return None
            fname = rest[1:end].strip()
            return (fname, False) if fname else None
        fname = _extract_quoted_filename(rest)
        return (fname, True) if fname else None
    return None


def _resolve_include_line(line: str, source_dir: str, include_dirs: List[str]) -> Optional[str]:
    """Resolve an INCLUDE / #include line to the full path of the included file.

    Returns the resolved path as a string, or None if not found.
    """
    parsed = _parse_include_line(line)
    if parsed is None:
        return None
    fname, search_source_dir = parsed

    # Search order: source dir first (Fortran INCLUDE and cpp quoted
    # #include), then include dirs.  The preprocess_file entry point puts
    # the source file's own directory at the head of include_dirs, so the
    # angle-bracket form (include dirs only, mirroring the C preprocessor)
    # still resolves sibling files — matching the real build, where the
    # Fortran compiler's include path covers the source directory.
    candidates = []
    if search_source_dir:
        candidates.append(os.path.join(source_dir, fname))
    for d in include_dirs:
        candidates.append(os.path.join(d, fname))

    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None



def _detect_fpp(raw_text: str) -> bool:
    """Detect whether ifort -fpp preprocessing applies.

    ifort's -fpp rewrites the column-72 filler of a continued character
    context as a ``$`` marker that participates in the literal/Hollerith
    value.  Files compiled WITHOUT preprocessing (Fortran_PREPROCESS OFF,
    declared via the NEEDS_NO_PREPROCESS marker in a comment line) follow
    ifort's native behaviour instead: the filler is ignored.  gfortran
    always preserves the filler, so fpp only matters for ifort.
    """
    for line in raw_text.split("\n"):
        if line[:1] in 'Cc*!' and 'NEEDS_NO_PREPROCESS' in line:
            return False
    return True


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
) -> Tuple[Any, Any, bool]:
    """Build the live SourceEventBundle, SourceTokenDAG, and is_free flag from raw source."""
    with open(filepath, "r", encoding="utf-8", errors="surrogateescape") as stream:
        raw_text = stream.read()
    records = candidate_records if isinstance(candidate_records, list) else []
    operation_sets: List[Tuple[str, ...]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("malformed external macro candidate record")
        operations = record.get("operations", [])
        if not isinstance(operations, list) or any(
                not isinstance(operation, str) for operation in operations):
            raise ValueError("malformed external macro operation set")
        operation_sets.append(tuple(operations))

    arena = GuardArena()
    source_file_id = FileID((os.path.normcase(os.path.realpath(filepath)),))
    source_id = SourceID(("source-file", *source_file_id.key))
    source_kind = MacroCandidateSourceKind.COMPILE_COMMANDS
    source_path = ""
    source_digest = ""
    complete = bool(records) and all(
        record.get("candidate_universe_complete") is True
        for record in records if isinstance(record, dict))
    if records and isinstance(records[0], dict):
        first_record = records[0]
        candidate_source_kind = first_record.get("candidate_source_kind")
        if candidate_source_kind == "explicit_input":
            source_kind = MacroCandidateSourceKind.EXPLICIT_INPUT
        elif candidate_source_kind == "unknown":
            source_kind = MacroCandidateSourceKind.UNKNOWN
        source_path = str(first_record.get("candidate_source_path", ""))
        source_digest = str(first_record.get("candidate_source_digest", ""))
    candidates = external_macro_candidates_from_operation_sets(
        source_id, tuple(operation_sets), arena,
        source_kind=source_kind, source_path=source_path,
        source_digest=source_digest,
        candidate_universe_complete=complete,
    )

    def resolve_include(name: str, including_path: str) -> Optional[str]:
        return _resolve_include_line(
            f'#include "{name}"', os.path.dirname(including_path), include_dirs)

    def load_source(path: str) -> Optional[str]:
        try:
            with open(path, "r", encoding="utf-8", errors="surrogateescape") as stream:
                return stream.read()
        except OSError:
            return None

    is_fixed = fixed_format if fixed_format is not None else _is_fixed_format(filepath)
    compiler_predefines: Tuple[str, ...] = ()
    if operation_sets:
        if fc == "gfortran":
            compiler_predefines = ("__GFORTRAN__",)
        elif fc in ("ifort", "ifx"):
            compiler_predefines = ("__INTEL_COMPILER",)
    bundle = build_source_event_bundle(
        raw_text, filepath, resolve_include, load_source,
        external_macro_candidates=candidates, guard_arena=arena,
        external_macro_candidate_universe_complete=complete,
        fixed_form=is_fixed,
        compiler_predefines=compiler_predefines,
        # With several commands the per-file flags are only a compatibility
        # projection. Do not let the last command select a source variant.
        active_operations=active_operations if len(operation_sets) <= 1 else (),
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=fixed_format, fc=fc, fpp=_detect_fpp(raw_text))
    is_free = not is_fixed
    return bundle, dag, is_free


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
