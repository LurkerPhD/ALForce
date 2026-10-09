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


def ast_to_dict(node: Any) -> Any:
    """Convert an AST node to a JSON-serializable dict."""
    if node is None:
        return None

    if isinstance(node, (list, tuple)):
        return [ast_to_dict(n) for n in node]

    if not hasattr(node, "__dict__") and not isinstance(node, dict):
        return node

    if hasattr(node, "__dataclass_fields__"):
        return _dataclass_to_dict(node)
    if hasattr(node, "__dict__"):
        return _plain_to_dict(node)
    if isinstance(node, dict):
        return {k: ast_to_dict(v) for k, v in node.items()}
    return {}


def _dataclass_to_dict(node: Any) -> Dict[str, Any]:
    """Serialize a dataclass AST node (declared fields + dynamic attrs)."""
    # Use __type__ if set in __dict__ (e.g. PAUSE), else use class name.
    result = {"__type__": node.__dict__.get("__type__", type(node).__name__)}
    for field_name in node.__dataclass_fields__:
        value = getattr(node, field_name)
        if field_name == "node_type":
            if value is not None:
                result["node_type"] = value.value if hasattr(value, 'value') else value
            continue
        if isinstance(value, (list, tuple)):
            result[field_name] = [ast_to_dict(v) for v in value]
        elif isinstance(value, (set, frozenset)):
            result[field_name] = [ast_to_dict(v) for v in value]
        elif hasattr(value, "__dataclass_fields__"):
            result[field_name] = ast_to_dict(value)
        elif isinstance(value, dict):
            result[field_name] = ast_to_dict(value)
        else:
            result[field_name] = value
    # Dynamic attributes set at runtime (e.g. loop_name on EXIT/CYCLE nodes)
    # live in __dict__ but are not declared dataclass fields.
    for key, value in node.__dict__.items():
        if key in node.__dataclass_fields__ or key in result:
            continue
        if key == "node_type":
            continue
        if isinstance(value, (list, tuple)):
            result[key] = [ast_to_dict(v) for v in value]
        elif hasattr(value, "__dataclass_fields__") or hasattr(value, "__dict__"):
            result[key] = ast_to_dict(value)
        else:
            result[key] = value
    return result


def _plain_to_dict(node: Any) -> Dict[str, Any]:
    """Serialize a plain (non-dataclass) AST node with ``__dict__``."""
    result = {}
    for key, value in node.__dict__.items():
        if key == "node_type":
            result["node_type"] = value.value if hasattr(value, 'value') else value
        elif isinstance(value, (list, tuple)):
            result[key] = [ast_to_dict(v) for v in value]
        elif hasattr(value, "__dataclass_fields__") or hasattr(value, "__dict__"):
            result[key] = ast_to_dict(value)
        else:
            result[key] = value
    return result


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
    # A preprocess-stage error (unresolvable cpp #include) is a conversion
    # failure: the original Fortran build's -I resolves the include, so
    # alforce is missing an include dir.  Do not parse a broken
    # preprocessed text — mark the file F2C_FAIL so the caller never emits
    # a .cpp that calls undefined symbols (MYSTRAN PRINT_BUILD_INFO).
    if finfo.get("status") == "error":
        return {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": [f"unresolved #include: {d}"
                       for d in finfo.get("unresolved_includes", [])],
        }

    text = finfo["preprocessed_text"]

    fmt = finfo.get("format", "")
    if fmt == "fixed":
        is_free = False
    elif fmt == "free":
        is_free = True
    else:
        is_free = source_path.endswith((".f90", ".F90", ".f95", ".F95", ".f03", ".F03", ".f08", ".F08"))

    result = parse_file(text, source_path, is_free)
    result["id"] = finfo["id"]
    result["source_path"] = source_path
    result["flags"] = finfo.get("flags", {})
    # The build's conditional-compilation branch scope, as line numbers of the
    # text just parsed (``None`` = the file has no conditional group).  Carried
    # on the FILE, because the question it answers — "does the build compile
    # this source line?" — is a property of the file, and the units parsed out
    # of it are the only place a HIR statement is born.  See
    # ``src/hir/branch_scope.py`` for what consumes it and why the analysis,
    # and not the emission, has to know.
    result["compiled_lines"] = finfo.get("compiled_lines")
    return result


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
