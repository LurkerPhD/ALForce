#!/usr/bin/env python3
"""
Step 5: TRANSFORM — Fortran AST to C++ IR transformation.

Runs the ``FortranToCppTransformer`` on each parsed file and
serializes the resulting CppIR into ``transform.json``.

Files that the transformer can't yet handle are marked with
status ``"unimplemented"`` so later steps can fall back to
the legacy path.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from src.pipeline_utils import read_json, write_json, setup_logging
from src.cpp_ir import cpp_type_to_dict


def _cppir_to_dict(tu) -> dict:
    """Serialize a CppTranslationUnit to a JSON-compatible dict."""
    result = {
        "source_path": tu.source_path,
        "header_name": tu.header_name,
        "includes": list(tu.includes),
        "forward_decls": list(tu.forward_decls),
        "extern_c_blocks": [],
        "global_vars": [],
        "common_blocks": [],
    }
    for block in tu.extern_c_blocks:
        block_dict = {"functions": []}
        for func in block.functions:
            func_dict = {
                "name": func.name,
                "return_type": cpp_type_to_dict(func.return_type),
                "params": [{"name": p.name, "is_void_ptr": p.is_void_ptr,
                            "type": cpp_type_to_dict(p.type)} for p in func.params],
                "is_entry": func.is_entry,
                "entry_shift": func.entry_shift,
                "comment": func.comment,
                # Body is complex — store as placeholder for now
                "body_size": len(func.body),
                "body_handled": bool(func.body),
            }
            block_dict["functions"].append(func_dict)
        result["extern_c_blocks"].append(block_dict)
    # Store body content separately for larger files
    result["_function_bodies"] = {
        func.name: [
            {"__stmt_type__": type(s).__name__}
            for s in func.body
        ]
        for block in tu.extern_c_blocks
        for func in block.functions
    }
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Step 5: Transform Fortran AST to C++ IR")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    parser.add_argument("--int8", action="store_true", help="INTEGER is 8 bytes")
    parser.add_argument("--real8", action="store_true", help="REAL is 8 bytes")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step5_transform")

    parse_result = read_json(args.work_dir, "parse.json")
    analyze_result = read_json(args.work_dir, "analyze.json")

    from src.transformer.transformer import FortranToCppTransformer

    config = {
        "int_width": 8 if args.int8 else 4,
        "real_width": 8 if args.real8 else 4,
        "name_suffix": "_",
    }
    transformer = FortranToCppTransformer(config)

    transform_result = {
        "step": "transform",
        "files": [],
        "total_transformed": 0,
    }

    for finfo in parse_result["files"]:
        if finfo["status"] != "ok":
            continue

        try:
            tu = transformer.transform_file(finfo, analyze_result)
            if tu is not None:
                tu_dict = _cppir_to_dict(tu)
                transform_result["files"].append({
                    "id": finfo["id"],
                    "source_path": finfo.get("source_path", ""),
                    "status": "cppir",
                    "cppir": tu_dict,
                })
                transform_result["total_transformed"] += 1
            else:
                transform_result["files"].append({
                    "id": finfo["id"],
                    "source_path": finfo.get("source_path", ""),
                    "status": "unimplemented",
                })
        except Exception as e:
            print(f"  [WARN] Transformer failed for {finfo.get('source_path', '?')}: {e}",
                  file=sys.stderr)
            transform_result["files"].append({
                "id": finfo["id"],
                "source_path": finfo.get("source_path", ""),
                "status": "unimplemented",
            })

    write_json(args.work_dir, "transform.json", transform_result)
    ok_count = sum(1 for f in transform_result["files"] if f["status"] == "cppir")
    skip_count = sum(1 for f in transform_result["files"] if f["status"] == "unimplemented")
    print(f"Transformed {ok_count} file(s) to CppIR ({skip_count} not yet implemented)")


if __name__ == "__main__":
    main()
