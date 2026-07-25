#!/usr/bin/env python3
"""
Step 6: GENERATE — C++ code generation.

Uses the transformer + CppIR emitter exclusively (no old generator).
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from src.pipeline_utils import read_json, write_json, setup_logging


def _generate_module_stub(unit: dict) -> str:
    mod_name = unit.get("name", "")
    lines = [f"module {mod_name}", "  implicit none", "contains"]
    for proc in unit.get("contains", []):
        ptype = proc.get("__type__", "")
        pname = proc.get("name", "")
        params = proc.get("params", [])
        body = proc.get("body", [])
        param_types = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                attrs = stmt.get("attributes", [])
                intent = ""
                for attr in attrs:
                    a = attr.upper()
                    if a in ("INTENT_IN", "INTENT(IN)"): intent = "intent(in)"
                    elif a in ("INTENT_OUT", "INTENT(OUT)"): intent = "intent(out)"
                    elif a in ("INTENT_INOUT", "INTENT(INOUT)"): intent = "intent(inout)"
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if vn: param_types[vn] = (vt, intent)
        param_decls = []
        for p in params:
            pn = p.get("name", "").lower()
            pt, pi = param_types.get(pn, ("", ""))
            if pt: param_decls.append(f"    {pt}, {pi} :: {pn}" if pi else f"    {pt} :: {pn}")
        pnames = ", ".join(p["name"] for p in params)
        if ptype == "Subroutine":
            lines += ["", f"  subroutine {pname}({pnames})"] + param_decls + [f"  end subroutine {pname}"]
        elif ptype == "Function":
            ret = proc.get("return_type", "")
            h = f"  {ret} function {pname}({pnames})" if ret else f"  function {pname}({pnames})"
            lines += ["", h] + param_decls + [f"  end function {pname}"]
    lines += [f"end module {mod_name}", ""]
    return "\n".join(lines)


def _generate_fallback_for_file(source_path: str, base: str,
                                 new_files: dict, finfo: dict):
    """Generate fallback .h/.cpp for a file the transformer cannot handle.

    Extracts subroutine/function names from the parse_result units and
    generates extern "C" stubs so the build can proceed.
    """
    import re
    units = finfo.get("units", [])
    func_names = []

    for unit in units:
        utype = unit.get("__type__", "")
        name = unit.get("name", "")
        if utype in ("Subroutine", "Function") and name:
            func_names.append(name)
        # Also collect contained procedures
        for child in unit.get("contains", []):
            cname = child.get("name", "")
            if cname:
                func_names.append(cname)
        # Also collect ENTRY points
        for entry in unit.get("entries", []):
            ename = entry.get("name", "")
            if ename:
                func_names.append(ename)

    if not func_names:
        # No functions found — generate empty stub
        new_files[f"{base}.cpp"] = (
            f"// Fallback stub for: {source_path}\n"
            f'#include "{base}.h"\n'
        )
        new_files[f"{base}.h"] = (
            f"// Fallback header for: {source_path}\n"
            f"#ifndef F2C_FALLBACK_{base.upper().replace('.','_').replace('-','_')}_H\n"
            f"#define F2C_FALLBACK_{base.upper().replace('.','_').replace('-','_')}_H\n"
            f"#endif\n"
        )
        return

    guard = base.upper().replace(".", "_").replace("-", "_")
    safe_names = sorted(set(n.replace("-", "_") for n in func_names))

    # Header
    hdr_lines = [
        f"// Fallback header for unconverted Fortran file: {source_path}",
        f"#ifndef F2C_FALLBACK_{guard}_H",
        f"#define F2C_FALLBACK_{guard}_H",
        "",
        '#include "runtime/common.h"',
        '#include "runtime/abi_mangle.h"',
        "",
        'extern "C" {',
    ]
    for sn in safe_names:
        hdr_lines.append(f'    void F2C_ABI_PROC({sn})(void);')
    hdr_lines.append('} // extern "C"')
    hdr_lines.append("")
    hdr_lines.append(f"#endif // F2C_FALLBACK_{guard}_H")
    new_files[f"{base}.h"] = "\n".join(hdr_lines) + "\n"

    # Source
    cpp_lines = [
        f"// Fallback stub for unconverted Fortran file: {source_path}",
        f'#include "runtime/common.h"',
        f'#include "runtime/abi_mangle.h"',
        f'#include "{base}.h"',
        "",
        'extern "C" {',
    ]
    for sn in safe_names:
        cpp_lines.append(f'void F2C_ABI_PROC({sn})(void) {{}}')
    cpp_lines.append('} // extern "C"')
    new_files[f"{base}.cpp"] = "\n".join(cpp_lines) + "\n"


def run_generate(work_dir, output_dir,
                 parse_result=None, analyze_result=None,
                 int8=False, real8=False,
                 fno_automatic=False, fc="gfortran",
                 inplace=False):
    if not hasattr(run_generate, "_log_setup"):
        setup_logging(work_dir, "step6_generate")
        run_generate._log_setup = True

    if parse_result is None: parse_result = read_json(work_dir, "parse.json")
    manifest = read_json(work_dir, "manifest.json")

    src_dir_map = {}
    for e in manifest.get("files", []):
        base = os.path.splitext(os.path.basename(e.get("path", "")))[0]
        src_dir_map[base] = os.path.dirname(e.get("path", ""))

    if not inplace: os.makedirs(output_dir, exist_ok=True)

    config = {
        "int_width": 8 if int8 else 4, "real_width": 8 if real8 else 4,
        "name_suffix": "_", "fortran_compiler": fc, "saveall": fno_automatic,
    }

    from src.cpp_ir.emitter import CppEmitter
    from src.passes import (PassContext, PassPipeline, SymbolCollectorPass,
                             ImplicitResolverPass, EntryExpanderPass,
                             LowerToCppIRPass, FortranASTToHIRPass,
                             CommonLayoutPass, FormatCollectorPass,
                             CrossFileMapPass, CharLenPass, CallArgCountPass,
                             CommonLoweringPass,
                             EquivAnalyzerPass, BlockDataPass, TypeDeclPass,
                             CrossFileIncludePass,
                             SaveParamPass, ParamCollectPass, BlockDataGenPass)
    from src.passes.cray_pointer_resolver import CrayPointerResolverPass
    from src.passes.call_abi_classifier import CallABIClassifierPass
    from src.passes.decl_resolution import DeclResolutionPass
    from src.passes.param_resolution import ParamTypeResolutionPass
    from src.passes.flow_analysis import FlowAnalysisPass
    from src.passes.forward_decls import ForwardDeclPass
    from src.passes.cray_fixup import CrayPointerFixupPass
    from src.passes.common_data_init import CommonDataInitPass
    from src.passes.stmt_func_detect import StatementFunctionPass
    from src.diagnostics import DiagnosticCollector

    # ── Full pipeline: HIR passes → lowering → CppIR ──
    ctx = PassContext.from_config(config)
    ctx.work_dir = work_dir
    ctx.output_dir = output_dir
    pipeline = PassPipeline([
        FortranASTToHIRPass(),       # dict AST → typed HIR
        SymbolCollectorPass(),        # global symbols, COMMON blocks
        CrayPointerResolverPass(),    # Cray pointee → HirSymbol fields
        ImplicitResolverPass(),       # implicit type resolution
        StatementFunctionPass(),      # detect stmt funcs BEFORE lowering
        EntryExpanderPass(),          # ENTRY point detection
        CommonLayoutPass(),           # COMMON byte offsets
        CommonLoweringPass(),         # COMMON → CppIR nodes
        EquivAnalyzerPass(),          # EQUIVALENCE group collection
        BlockDataPass(),              # BlockData DATA init
        TypeDeclPass(),               # type declaration collection
        DeclResolutionPass(),         # resolve all decls → HirSymbol.cpp_type
        ParamTypeResolutionPass(),    # resolve param types (needed for void* deref)
        FormatCollectorPass(),        # FORMAT label→string mapping
        CrossFileMapPass(),           # function→file mapping
        CharLenPass(),                # CHARACTER*(*) detection + HirSymbol
        CallArgCountPass(),           # max args per callee
        FlowAnalysisPass(),           # DO loop flow analysis
        CallABIClassifierPass(),      # classify call arg ABI → HirCallArg
        ForwardDeclPass(),            # cross-file forward declarations
        CrossFileIncludePass(),       # cross-file #include directives
        SaveParamPass(),              # SAVE/PARAMETER symtab registration
        ParamCollectPass(),           # PARAMETER constant collection
        BlockDataGenPass(),           # BlockData constructor generation
        LowerToCppIRPass(),           # Fortran→CppIR lowering
        CrayPointerFixupPass(),       # Cray pointer fixup (post-lowering)
        CommonDataInitPass(),         # COMMON data initialization
    ])
    pipeline_result = pipeline.run(ctx, parse_result)
    dc = pipeline_result.diagnostics
    if dc.has_errors:
        print(f"  [WARN] Pipeline: {dc.error_count} error(s), {dc.warning_count} warning(s)",
              file=sys.stderr)

    n_implicit = sum(len(v) for v in getattr(ctx, 'implicit_types', {}).values())
    n_entries = sum(len(v) for v in getattr(ctx, 'entry_info', {}).values())
    n_symbols = len(getattr(ctx, 'global_symbols', {}))
    print(f"  [HIR] {n_symbols} symbols, {n_implicit} implicit vars, {n_entries} entry points")

    # ── Emit CppIR → .cpp/.h ──
    cpp_units = getattr(ctx, '_cpp_units', [])
    shared = getattr(ctx, '_shared_headers', {})
    lower_errors = getattr(ctx, '_lower_errors', [])

    emitter = CppEmitter()
    new_files = {}
    errors = list(lower_errors)

    for tu in cpp_units:
        sp = tu.source_path
        base = os.path.splitext(os.path.basename(sp))[0]
        try:
            new_files[f"{base}.cpp"] = emitter.emit_translation_unit(tu)
            new_files[f"{base}.h"] = emitter.emit_header(tu)
        except Exception as e:
            errors.append((sp, f"emitter: {e}"))
            _generate_fallback_for_file(sp, base, new_files,
                {"units": [], "status": "ok"})

    # Fallback for files that failed lowering
    for finfo in parse_result.get("files", []):
        if finfo.get("status") != "ok": continue
        sp = finfo.get("source_path", "")
        base = os.path.splitext(os.path.basename(sp))[0]
        if f"{base}.cpp" not in new_files:
            _generate_fallback_for_file(sp, base, new_files, finfo)

    if errors:
        for sp, err in errors:
            print(f"  [WARN] {sp}: {err}", file=sys.stderr)

    # ── Build result ──
    result_files = []
    for finfo in parse_result.get("files", []):
        if finfo.get("status") != "ok": continue
        sp = finfo.get("source_path", "")
        base = os.path.splitext(os.path.basename(sp))[0]
        entry = {
            "file": f"{base}.cpp", "header": f"{base}.h",
            "cpp_source": new_files.get(f"{base}.cpp", ""),
            "header_source": new_files.get(f"{base}.h", ""),
        }
        if f"{base}.cpp" not in new_files:
            entry["error"] = "codegen-failed"
        result_files.append(entry)

    result = {"files": result_files, "shared": shared,
              "diagnostics": dc.to_json()}

    # ── Write output files ──
    outputs = []
    for fout in result_files:
        if fout.get("error"): continue
        base_name = os.path.splitext(fout["file"])[0]
        cpp_src, hdr_src = fout["cpp_source"], fout["header_source"]
        if not inplace:
            os.makedirs(os.path.join(output_dir, os.path.dirname(base_name)), exist_ok=True)
            if cpp_src:
                p = os.path.join(output_dir, f"{base_name}.cpp")
                with open(p, "w") as f: f.write(cpp_src); outputs.append(p)
            if hdr_src:
                p = os.path.join(output_dir, f"{base_name}.h")
                with open(p, "w") as f: f.write(hdr_src); outputs.append(p)
        else:
            base_src = os.path.join(src_dir_map.get(base_name, ""), base_name)
            if cpp_src:
                with open(f"{base_src}.cpp", "w") as f: f.write(cpp_src); outputs.append(f"{base_src}.cpp")
            if hdr_src:
                with open(f"{base_src}.h", "w") as f: f.write(hdr_src); outputs.append(f"{base_src}.h")

    for fname, content in shared.items():
        p = os.path.join(output_dir, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(content); outputs.append(p)

    for fi in parse_result.get("files", []):
        for unit in fi.get("units", []):
            if unit.get("__type__") == "Module":
                stub = _generate_module_stub(unit)
                stub_path = os.path.join(output_dir, f"{unit['name']}_stub.f90")
                os.makedirs(os.path.dirname(stub_path), exist_ok=True)
                with open(stub_path, "w") as f: f.write(stub); outputs.append(stub_path)

    _wj = write_json
    _wj(work_dir, "generate.json", result)
    n_ok = sum(1 for f in result_files if not f.get("error"))
    n_err = len(errors)
    print(f"Generated {n_ok} file(s), {n_err} error(s), {len(outputs)} output(s)")
    return result


def main():
    p = argparse.ArgumentParser(description="Step 6: Generate C++ code")
    p.add_argument("--work-dir", default=".f2c_work")
    p.add_argument("--output-dir", default=".f2c_output")
    p.add_argument("--inplace", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--int8", action="store_true")
    p.add_argument("--real8", action="store_true")
    p.add_argument("--fno-automatic", action="store_true")
    p.add_argument("--fc", default="gfortran")
    args = p.parse_args()
    run_generate(work_dir=args.work_dir, output_dir=args.output_dir,
        int8=args.int8, real8=args.real8,
        fno_automatic=args.fno_automatic, fc=args.fc, inplace=args.inplace)


if __name__ == "__main__":
    main()
