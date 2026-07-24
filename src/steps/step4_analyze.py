#!/usr/bin/env python3
"""
Step 4: ANALYZE — Cross-file semantic analysis.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from src.pipeline_utils import read_json, write_json, setup_logging
from src.semantic.analyzer import SemanticAnalyzer
from src.semantic.type_resolver import TypeResolver


def run_analyze(work_dir: str, parse_result: dict = None, force: bool = False) -> dict:
    """Run semantic analysis and return analyze_result dict.

    Also writes parse.json (annotated) and analyze.json to work_dir.
    Can accept parse_result in-memory to avoid re-reading from disk.
    """
    setup_logging(work_dir, "step4_analyze")

    if parse_result is None:
        parse_result = read_json(work_dir, "parse.json")

    file_asts = []
    for finfo in parse_result["files"]:
        if finfo["status"] != "ok":
            continue
        file_asts.append({
            "file_id": finfo["id"],
            "source_path": finfo.get("source_path", ""),
            "units": finfo.get("units", []),
        })

    from src.diagnostics import DiagnosticCollector
    dc = DiagnosticCollector()
    analyzer = SemanticAnalyzer(diagnostics=dc)
    result = analyzer.analyze(file_asts)

    # Attach diagnostics from semantic analysis
    result["diagnostics"] = dc.to_json()

    symbols = result.get("global_symbols", {})
    for finfo in parse_result["files"]:
        if finfo["status"] != "ok":
            continue
        resolver = TypeResolver(symbols)
        for unit in finfo.get("units", []):
            resolver.resolve_unit(unit)
            for sub in unit.get("contains", []):
                resolver.resolve_unit(sub)

    write_json(work_dir, "parse.json", parse_result)

    result["step"] = "analyze"
    write_json(work_dir, "analyze.json", result)

    print(f"Analyzed {len(file_asts)} file(s)")
    print(f"  Symbols: {len(result['global_symbols'].get('subroutines', []))} subroutines, "
          f"{len(result['global_symbols'].get('functions', []))} functions")
    print(f"  COMMON blocks: {len(result['common_blocks'])}")
    print(f"  Call graph edges: {len(result['call_graph'])}")
    print(f"  Warnings: {len(result['warnings'])}")
    print(f"  Diagnostics: {dc.error_count} error(s), {dc.warning_count} warning(s)")

    return result


def main():
    parser = argparse.ArgumentParser(description="Step 4: Semantic analysis")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()
    run_analyze(args.work_dir, force=args.force)


if __name__ == "__main__":
    main()
