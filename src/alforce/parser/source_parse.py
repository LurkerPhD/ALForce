"""Pure Fortran preprocessing, token-DAG construction, and SourceProgram parsing helpers."""

from __future__ import annotations

from collections.abc import Callable
import os
from typing import Any, List, Optional, Tuple

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import FileID, SourceID
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    external_macro_candidates_from_operation_sets,
    path_uses_cpp,
    standard_cpp_date_time_predefines,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import MacroCandidateSourceKind
from alforce.hir.source_normalization import _is_fixed_format
from alforce.hir.source_program_builder import build_source_program
from alforce.parser.guarded import parse_token_dag


def _extract_quoted_filename(text: str) -> Optional[str]:
    """Extract the quoted file name from an include directive's tail."""
    for q in ("'", '"'):
        if q in text:
            parts = text.split(q)
            if len(parts) >= 3:
                return parts[1]
    return None


def _parse_include_line(line: str) -> Optional[Tuple[str, bool]]:
    """Parse an INCLUDE / #include directive line as ``(filename, search_source_dir)``."""
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.upper().startswith("INCLUDE "):
        fname = _extract_quoted_filename(stripped[8:].strip())
        return (fname, True) if fname else None
    if stripped.startswith("#"):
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


def resolve_include_line(line: str, source_dir: str, include_dirs: List[str]) -> Optional[str]:
    """Resolve an INCLUDE / #include line to the full path of the included file."""
    parsed = _parse_include_line(line)
    if parsed is None:
        return None
    fname, search_source_dir = parsed
    candidates = []
    if search_source_dir:
        candidates.append(os.path.join(source_dir, fname))
    for d in include_dirs:
        candidates.append(os.path.join(d, fname))
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def detect_fpp(raw_text: str) -> bool:
    """Detect whether ifort ``-fpp`` preprocessing applies for *raw_text*."""
    for line in raw_text.split("\n"):
        if line[:1] in "Cc*!" and "NEEDS_NO_PREPROCESS" in line:
            return False
    return True


def build_source_models(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
    active_operations: Tuple[str, ...] = (),
    cpp: Optional[bool] = None,
    open_fn: Callable[..., Any] | None = None,
) -> Tuple[Any, Any, bool]:
    """Build the live SourceEventBundle, SourceTokenDAG, and is_free flag from raw source."""
    opener = open_fn if open_fn is not None else open
    with opener(filepath, "r", encoding="utf-8", errors="surrogateescape") as stream:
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
        return resolve_include_line(
            f'#include "{name}"', os.path.dirname(including_path), include_dirs)

    def load_source(path: str) -> Optional[str]:
        try:
            with opener(path, "r", encoding="utf-8", errors="surrogateescape") as stream:
                return stream.read()
        except OSError:
            return None

    is_fixed = fixed_format if fixed_format is not None else _is_fixed_format(filepath)
    effective_cpp = path_uses_cpp(filepath) if cpp is None else bool(cpp)
    compiler_predefines: List[str | Tuple[str, str]] = []
    if operation_sets:
        if fc == "gfortran":
            compiler_predefines.append("__GFORTRAN__")
        elif fc in ("ifort", "ifx"):
            compiler_predefines.append("__INTEL_COMPILER")
    if effective_cpp:
        compiler_predefines.extend(standard_cpp_date_time_predefines())
    bundle = build_source_event_bundle(
        raw_text, filepath, resolve_include, load_source,
        external_macro_candidates=candidates, guard_arena=arena,
        external_macro_candidate_universe_complete=complete,
        fixed_form=is_fixed,
        compiler_predefines=tuple(compiler_predefines),
        active_operations=active_operations if len(operation_sets) <= 1 else (),
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=fixed_format, fc=fc, fpp=detect_fpp(raw_text), cpp=cpp)
    is_free = not is_fixed
    return bundle, dag, is_free


def parse_file_to_source_program(
    source_path: str,
    include_dirs: list[str],
    compiler: str,
) -> Any | None:
    """Preprocess and parse *source_path* directly into a validated SourceProgram."""
    bundle, dag, is_free = build_source_models(
        source_path,
        include_dirs,
        fc=compiler,
        fixed_format=None,
        candidate_records=[],
    )
    if dag.diagnostics:
        return None
    syntax_program = parse_token_dag(dag, source_path=source_path, free_format=is_free)
    return build_source_program(syntax_program, bundle, dag)
