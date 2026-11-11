#!/usr/bin/env python3
"""
Step 3: PARSE — Fortran lexical analysis and parsing.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import os

import argparse
from typing import Any, Dict
from src.pipeline_utils import read_json, write_json, setup_logging
from src.lexer.lexer import FortranLexer
from src.parser.parser import FortranParser, ParseError
from src.hir.source_event_builder import (
    source_event_bundle_from_data,
    source_token_dag_from_data,
)
from src.parser.guarded import GuardedSyntaxChoice, GuardedSyntaxProgram, parse_token_dag
from src.hir.source_program_builder import (
    build_source_program, source_program_to_data,
)


def ast_to_dict(node: Any) -> Any:
    """Convert an AST node to a JSON-serializable dict.

    The SHAPE is ``ast_nodes.ast_node_to_dict``'s (stated once, beside the
    classes it describes); this is the entry the parse step publishes under.
    """
    from src.ast_nodes import ast_node_to_dict
    return ast_node_to_dict(node)


def parse_file(file_text: str, source_file: str, free_format: bool) -> dict:
    """Parse a single Fortran file and return AST as dict."""
    # Tokenize
    lexer = FortranLexer(file_text, source_file, free_format)
    tokens = lexer.tokenize()

    # Create diagnostics collector for this file
    from src.diagnostics import DiagnosticCollector
    dc = DiagnosticCollector()

    # Parse
    parser = FortranParser(tokens, source_file, diagnostics=dc)
    try:
        units = parser.parse()
        errors = parser.errors if hasattr(parser, 'errors') else []
    except ParseError as e:
        # A single unparseable file must not abort the whole batch.  Treat
        # it as a per-file parse failure so run_parse prints ``[FAIL]`` and
        # ``parse_pipeline_failures`` can mark the stem F2C_FAIL.
        units = []
        errors = [str(e)]

    # Collect parser diagnostics
    parse_diags = dc.to_json()

    # Convert to dict
    units_dict = [ast_to_dict(u) for u in units]

    result_errors = [str(e) for e in errors]
    result_status = "error" if not units_dict and errors else "ok"

    return {
        "units": units_dict,
        "errors": result_errors,
        "diagnostics": parse_diags,
        "warnings": [],
        "status": result_status,
    }


def _parse_file_worker(finfo: dict) -> dict:
    """Parse a single preprocessed file (runs in a worker process).

    Standalone module-level function so it is picklable by the process pool.
    Returns the same per-file result dict run_parse assembles.
    """
    source_path = finfo["source_path"]
    dag_data = finfo.get("source_token_dag")
    if not isinstance(dag_data, dict):
        return {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": ["preprocess result is missing the authoritative SourceTokenDAG"],
        }

    dag = source_token_dag_from_data(dag_data)
    bundle_data = finfo.get("source_event_bundle")
    if not isinstance(bundle_data, dict):
        return {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": ["preprocess result is missing the authoritative SourceEventBundle"],
            "source_token_dag": dag_data,
        }
    bundle = source_event_bundle_from_data(bundle_data)
    if dag.diagnostics:
        diagnostics = [
            f"{diagnostic.code}: {diagnostic.message}"
            for diagnostic in dag.diagnostics
        ]
        return {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": diagnostics,
            "source_token_dag": dag_data,
        }

    fmt = finfo.get("format", "")
    if fmt == "fixed":
        is_free = False
    elif fmt == "free":
        is_free = True
    else:
        is_free = source_path.endswith((".f90", ".F90", ".f95", ".F95", ".f03", ".F03", ".f08", ".F08"))

    try:
        syntax_program = parse_token_dag(
            dag, source_path=source_path, free_format=is_free)
        source_program = build_source_program(syntax_program, bundle, dag)
    except (ParseError, ValueError) as error:
        return {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": [str(error)],
            "source_token_dag": dag_data,
        }
    has_guarded_choices = any(
        isinstance(item, GuardedSyntaxChoice) for item in syntax_program.items)
    result: dict[str, Any]
    if has_guarded_choices:
        result = {
            "units": [],
            "errors": [
                "guarded grammar alternatives were preserved; semantic lowering "
                "requires the R2 BoundProgram consumer",
            ],
            "diagnostics": [],
            "warnings": [],
            "status": "error",
        }
    else:
        from src.ast_nodes import ast_node_to_dict
        result = {
            "units": [ast_node_to_dict(item) for item in syntax_program.items],
            "errors": [],
            "diagnostics": [],
            "warnings": [],
            "status": "ok",
        }
    result["id"] = finfo["id"]
    result["source_path"] = source_path
    result["flags"] = finfo.get("flags", {})
    result["guarded_syntax"] = _guarded_syntax_program_to_data(syntax_program)
    result["source_program"] = source_program_to_data(source_program)
    result["source_event_bundle"] = bundle_data
    result["source_token_dag"] = dag_data
    result["source_model_required"] = True
    return result


def _guarded_syntax_program_to_data(program: GuardedSyntaxProgram) -> dict:
    from dataclasses import fields, is_dataclass
    from enum import Enum
    from src.ast_nodes import ast_node_to_dict

    def convert_choice(item: GuardedSyntaxChoice) -> dict:
        return {
            "record": "GuardedSyntaxChoice",
            "continuation_key": list(item.continuation_key),
            "alternatives": [
                {
                    "record": "GuardedSyntaxAlternative",
                    "guard": {
                        "record": "GuardID",
                        "expression_key": list(
                            alternative.guard.expression_key),
                    },
                    "diagnostic": alternative.diagnostic,
                    "items": [convert(child) for child in alternative.items],
                }
                for alternative in item.alternatives
            ],
        }

    def convert_embedded(value: object) -> object:
        if isinstance(value, GuardedSyntaxChoice):
            return convert_choice(value)
        if isinstance(value, (list, tuple)):
            return [convert_embedded(child) for child in value]
        if isinstance(value, dict):
            return {key: convert_embedded(child) for key, child in value.items()}
        if isinstance(value, Enum):
            return value.value
        if is_dataclass(value) or hasattr(value, "__dict__"):
            source_fields = ({field.name: getattr(value, field.name)
                             for field in fields(value)}
                            if is_dataclass(value) else vars(value))
            encoded: dict[str, object] = {}
            if is_dataclass(value):
                encoded["__type__"] = vars(value).get("__type__", type(value).__name__)
            for key, child in source_fields.items():
                if key == "node_type":
                    if child is not None:
                        encoded[key] = getattr(child, "value", child)
                    continue
                encoded[key] = convert_embedded(child)
            return encoded
        return ast_node_to_dict(value)

    def convert(item: object) -> object:
        if isinstance(item, GuardedSyntaxChoice):
            return convert_choice(item)
        return convert_embedded(item)

    return {
        "record": "GuardedSyntaxProgram",
        "source_id": {"record": "SourceID", "key": list(program.source_id.key)},
        "items": [convert(item) for item in program.items],
        "guard_domain": {
            "max_atoms": program.guard_domain.max_atoms,
            "atoms": [
                {"key": atom.key, "source_key": list(atom.source_key),
                 "epoch_key": list(atom.epoch_key), "tokens": list(atom.tokens)}
                for atom in program.guard_domain.atoms
            ],
            "groups": [
                {"key": group.key,
                 "arm_guards": [{
                     "record": "GuardID",
                     "expression_key": list(guard.expression_key),
                 }
                                for guard in group.arm_guards],
                 "complete": group.complete}
                for group in program.guard_domain.groups
            ],
            "constraints": [{
                "record": "GuardID",
                "expression_key": list(guard.expression_key),
            }
                            for guard in program.guard_domain.constraints],
            "unknowns": list(program.guard_domain.unknowns),
        },
    }


def run_parse(work_dir: str, force: bool = False, jobs: int = 0) -> dict:
    """Parse all preprocessed files and return parse_result dict.

    Files are independent, so they are parsed in parallel across worker
    processes (``ProcessPoolExecutor``).  Results are collected in input
    order so parse.json is byte-identical to a serial run.  Falls back to
    serial when only one worker is available or the pool cannot start.

    Also writes parse.json to work_dir for caching/debugging.
    """
    setup_logging(work_dir, "step3_parse")

    preproc = read_json(work_dir, "preproc.json")
    files = preproc["files"]

    if jobs <= 0:
        jobs = min(os.cpu_count() or 1, len(files))

    if jobs <= 1 or len(files) <= 1:
        results = [_parse_file_worker(f) for f in files]
    else:
        # multiprocessing.Pool.imap is used instead of ProcessPoolExecutor.map:
        # the latter serializes each task/result through separate queues with
        # heavy overhead (~10s for this workload), while Pool.imap with a
        # chunksize transfers batched results in ~1.5s.
        from multiprocessing import Pool
        chunksize = max(1, min(32, len(files) // (jobs * 4)))
        try:
            with Pool(processes=jobs) as pool:
                results = list(pool.imap(_parse_file_worker, files, chunksize=chunksize))
        except (OSError, EOFError, BrokenPipeError):
            # Pool unavailable (e.g. restricted fork / low memory) → serial.
            results = [_parse_file_worker(f) for f in files]

    parse_result = {
        "step": "parse",
        "files": results,
    }

    for result in results:
        status = "OK" if result["status"] == "ok" else "FAIL"
        print(f"  [{status}] {result['source_path']}")

    write_json(work_dir, "parse.json", parse_result)

    ok_count = sum(1 for f in results if f["status"] == "ok")
    print(f"Parsed {ok_count}/{len(results)} file(s) successfully")

    return parse_result


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 3: Parse Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()
    run_parse(args.work_dir, args.force)


if __name__ == "__main__":
    main()
