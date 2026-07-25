#!/usr/bin/env python3
"""
Step 5: TRANSFORM — Fortran AST to C++ IR transformation.

Runs the 18-pass HIR pipeline (via ``LowerToCppIRPass``) and
serializes the resulting CppIR into ``transform.json``.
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
    parser.add_argument("--debug", action="store_true",
                        help="Dump intermediate JSON after each pass")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step5_transform")

    parse_result = read_json(args.work_dir, "parse.json")

    # ── Run 18-pass HIR pipeline to get CppTranslationUnits ──
    from src.passes.infrastructure import PassContext, PassPipeline
    from src.passes.ast_to_hir import FortranASTToHIRPass
    from src.passes.symbol_collector import SymbolCollectorPass
    from src.passes.implicit_resolver import ImplicitResolverPass
    from src.passes.entry_expander import EntryExpanderPass
    from src.passes.analysis_passes import CommonLayoutPass, FormatCollectorPass, CrossFileMapPass, CharLenPass, CallArgCountPass
    from src.passes.common_lowering import CommonLoweringPass
    from src.passes.body_passes import EquivAnalyzerPass, BlockDataPass, TypeDeclPass
    from src.passes.cross_file import CrossFileIncludePass
    from src.passes.post_passes import SaveParamPass, ParamCollectPass, BlockDataGenPass
    from src.passes.cray_pointer_resolver import CrayPointerResolverPass
    from src.passes.call_abi_classifier import CallABIClassifierPass
    from src.passes.decl_resolution import DeclResolutionPass
    from src.passes.forward_decls import ForwardDeclPass
    from src.passes.param_resolution import ParamTypeResolutionPass
    from src.passes.flow_analysis import FlowAnalysisPass
    from src.passes.lower_to_cppir import LowerToCppIRPass
    from src.passes.cray_fixup import CrayPointerFixupPass
    from src.passes.common_data_init import CommonDataInitPass
    from src.passes.stmt_func_detect import StatementFunctionPass

    ctx = PassContext.from_config({
        "int_width": 8 if args.int8 else 4,
        "real_width": 8 if args.real8 else 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    ctx.work_dir = args.work_dir

    pipeline = PassPipeline([
        FortranASTToHIRPass(),
        SymbolCollectorPass(),
        CrayPointerResolverPass(),
        ImplicitResolverPass(),
        StatementFunctionPass(),     # detect stmt funcs BEFORE lowering
        EntryExpanderPass(),
        CommonLayoutPass(),
        CommonLoweringPass(),
        EquivAnalyzerPass(),
        BlockDataPass(),
        TypeDeclPass(),
        DeclResolutionPass(),
        ParamTypeResolutionPass(),
        FormatCollectorPass(),
        CrossFileMapPass(),
        CharLenPass(),
        CallArgCountPass(),
        FlowAnalysisPass(),
        CallABIClassifierPass(),
        ForwardDeclPass(),
        CrossFileIncludePass(),
        SaveParamPass(),
        ParamCollectPass(),
        BlockDataGenPass(),
        LowerToCppIRPass(),
        CrayPointerFixupPass(),
        CommonDataInitPass(),
    ])
    if args.debug:
        import os
        pipeline.debug = True
        pipeline.debug_dir = os.path.join(args.work_dir, "pass_debug")
        os.makedirs(pipeline.debug_dir, exist_ok=True)
        print(f"[DEBUG] Dumping pass snapshots to {pipeline.debug_dir}", file=sys.stderr)
    pipeline.run(ctx, parse_result)
    cpp_units = getattr(ctx, '_cpp_units', [])
    lower_errors = getattr(ctx, '_lower_errors', [])

    # ── Build transform.json from CppTranslationUnits ──
    transform_result = {
        "step": "transform",
        "files": [],
        "total_transformed": 0,
    }

    for tu in cpp_units:
        tu_dict = _cppir_to_dict(tu)
        transform_result["files"].append({
            "id": "auto",
            "source_path": tu.source_path,
            "status": "cppir",
            "cppir": tu_dict,
        })
        transform_result["total_transformed"] += 1

    # Mark files not produced by pipeline as unimplemented
    all_sources = {f.get("source_path", "") for f in parse_result.get("files", [])}
    produced_sources = {tu.source_path for tu in cpp_units}
    for sp in all_sources - produced_sources:
        transform_result["files"].append({
            "id": "auto",
            "source_path": sp,
            "status": "unimplemented",
        })

    if lower_errors:
        for sp, err in lower_errors:
            print(f"  [WARN] {sp}: {err}", file=sys.stderr)

    write_json(args.work_dir, "transform.json", transform_result)
    ok_count = sum(1 for f in transform_result["files"] if f["status"] == "cppir")
    skip_count = sum(1 for f in transform_result["files"] if f["status"] == "unimplemented")
    print(f"Transformed {ok_count} file(s) to CppIR ({skip_count} not yet implemented)")


if __name__ == "__main__":
    main()
