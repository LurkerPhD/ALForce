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


def run_generate(work_dir, output_dir,
                 parse_result=None, analyze_result=None,
                 int8=False, real8=False,
                 fno_automatic=False, fc="gfortran",
                 inplace=False):
    if not hasattr(run_generate, "_log_setup"):
        setup_logging(work_dir, "step6_generate")
        run_generate._log_setup = True

    if parse_result is None: parse_result = read_json(work_dir, "parse.json")
    if analyze_result is None: analyze_result = read_json(work_dir, "analyze.json")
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

    from src.transformer.transformer import FortranToCppTransformer
    from src.cpp_ir.emitter import CppEmitter
    from src.cpp_ir.validation import validate_translation_unit

    transformer = FortranToCppTransformer(config)
    emitter = CppEmitter()
    transformer.build_cross_file_map(parse_result)

    module_proc_map = {}
    for finfo in parse_result.get("files", []):
        for unit in finfo.get("units", []):
            if unit.get("__type__") == "Module":
                mn = unit.get("name", "").lower()
                for c in unit.get("contains", []):
                    cn = c.get("name", "").lower()
                    if cn: module_proc_map[cn] = mn
    transformer._module_proc_map = module_proc_map

    new_files = {}
    all_cbs = []
    errors = []
    for finfo in parse_result.get("files", []):
        if finfo.get("status") != "ok": continue
        sp = finfo.get("source_path", "")
        base = os.path.splitext(os.path.basename(sp))[0]
        try:
            tu = transformer.transform_file(finfo, analyze_result)
        except Exception as e:
            errors.append((sp, str(e)))
            continue
        if tu is None:
            errors.append((sp, "transformer returned None"))
            continue
        # Validate IR before emitting (non-fatal — warnings only during migration)
        try:
            validate_translation_unit(tu)
        except Exception as ve:
            print(f"  [IR] {sp}: {ve}", file=sys.stderr)
        try:
            new_files[f"{base}.cpp"] = emitter.emit_translation_unit(tu)
            new_files[f"{base}.h"] = emitter.emit_header(tu)
            all_cbs.extend(tu.common_blocks)
        except Exception as e:
            errors.append((sp, f"emitter: {e}"))
            new_files.pop(f"{base}.cpp", None)
            new_files.pop(f"{base}.h", None)

    if errors:
        for sp, err in errors:
            print(f"  [WARN] {sp}: {err}", file=sys.stderr)

    shared = {}
    if all_cbs:
        seen = set()
        uq = []
        for cb in all_cbs:
            if cb.cpp_name not in seen: seen.add(cb.cpp_name); uq.append(cb)
        shared["common_blocks.h"] = emitter.emit_common_blocks_header(uq)
        shared["common_blocks.cpp"] = emitter.emit_common_blocks_source(uq)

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
            entry["error"] = "new-codegen-failed"
        result_files.append(entry)

    result = {"files": result_files, "shared": shared}

    # Write output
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

        if inplace:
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
