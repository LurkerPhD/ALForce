#!/usr/bin/env python3
"""
Step 6: GENERATE — C++ code generation.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from pathlib import Path
from src.pipeline_utils import read_json, write_json, setup_logging
from src.codegen.generator import CppGenerator


def _generate_module_stub(unit: dict) -> str:
    """Generate a minimal Fortran module stub with interface declarations only.
    
    The stub has CONTAINS with procedure parameter declarations but no 
    implementation bodies. It is used by CMake to generate the .mod file
    when the actual module source is no longer available (converted to C++).
    """
    mod_name = unit.get("name", "")
    lines = [f"module {mod_name}", "  implicit none", "contains"]
    for proc in unit.get("contains", []):
        ptype = proc.get("__type__", "")
        pname = proc.get("name", "")
        params = proc.get("params", [])
        body = proc.get("body", [])
        # Build a param-type map from body Declaration nodes
        param_types = {}  # name.lower() -> (type_str, intent_str)
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                attrs = stmt.get("attributes", [])
                intent = ""
                for attr in attrs:
                    a = attr.upper()
                    if a == "INTENT_IN" or a == "INTENT(IN)":
                        intent = "intent(in)"
                    elif a == "INTENT_OUT" or a == "INTENT(OUT)":
                        intent = "intent(out)"
                    elif a == "INTENT_INOUT" or a == "INTENT(INOUT)":
                        intent = "intent(inout)"
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if vn:
                            param_types[vn] = (vt, intent)
        # Build parameter declaration list
        param_decls = []
        for p in params:
            pn = p.get("name", "").lower()
            pt, pi = param_types.get(pn, ("", ""))
            if pt:
                if pi:
                    param_decls.append(f"    {pt}, {pi} :: {pn}")
                else:
                    param_decls.append(f"    {pt} :: {pn}")
        # Emit subroutine or function header
        if ptype == "Subroutine":
            lines.append("")
            lines.append(f"  subroutine {pname}({', '.join(p['name'] for p in params)})")
            for decl in param_decls:
                lines.append(decl)
            lines.append(f"  end subroutine {pname}")
        elif ptype == "Function":
            ret_type = proc.get("return_type", "")
            lines.append("")
            if ret_type:
                lines.append(f"  {ret_type} function {pname}({', '.join(p['name'] for p in params)})")
            else:
                lines.append(f"  function {pname}({', '.join(p['name'] for p in params)})")
            for decl in param_decls:
                lines.append(decl)
            lines.append(f"  end function {pname}")
    lines.append(f"end module {mod_name}")
    lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Step 6: Generate C++ code")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default=".f2c_output", help="Output directory")
    parser.add_argument("--inplace", action="store_true", help="Generate .cpp/.h next to original .f source")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    parser.add_argument("--int8", action="store_true", help="INTEGER is 8 bytes (Fortran -i8)")
    parser.add_argument("--real8", action="store_true", help="REAL is 8 bytes (Fortran -r8)")
    parser.add_argument("--fno-automatic", action="store_true",
                        help="All local variables are implicitly SAVE'd (gfortran -fno-automatic / ifort -save)")
    parser.add_argument("--fc", default="gfortran", help="Fortran compiler name (gfortran, ifort, etc.)")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step6_generate")

    parse_result = read_json(args.work_dir, "parse.json")
    manifest_result = read_json(args.work_dir, "manifest.json")
    analyze_result = read_json(args.work_dir, "analyze.json")

    # Build source path lookup: generated basename -> source directory
    src_dir_map = {}
    for entry in manifest_result.get("files", []):
        src_path = entry.get("path", "")
        base = os.path.splitext(os.path.basename(src_path))[0]
        src_dir = os.path.dirname(src_path) if not args.inplace else ""
        src_dir_map[base] = os.path.dirname(src_path)

    # Create output directory (not needed for --inplace)
    if not args.inplace:
        os.makedirs(args.output_dir, exist_ok=True)

    # Generate
    gen = CppGenerator(config={
        "int_width": 8 if args.int8 else 4,
        "real_width": 8 if args.real8 else 4,
        "name_suffix": "_",  # Both gfortran and ifort use _ suffix for COMMON blocks
        "fortran_compiler": args.fc,
        "saveall": args.fno_automatic,
    })
    try:
        result = gen.generate(parse_result, analyze_result)
    except Exception as e:
        # Try to find which source file was being processed
        current_file_id = getattr(gen, '_current_file_id', '')
        current_unit = getattr(gen, 'current_function', '')
        # Look up the source path from the file ID
        current_src = current_file_id
        if analyze_result and 'files' in analyze_result:
            for af in analyze_result['files']:
                if af.get('id', '') == current_file_id:
                    current_src = af.get('source_path', current_file_id)
                    break
        print(f"[ERROR] Generator crashed while processing: {current_src}", file=sys.stderr)
        if current_unit:
            print(f"[ERROR] Current function/subroutine: {current_unit}", file=sys.stderr)
        raise

    # Flush generator diagnostics (non-fatal warnings collected during codegen)
    diags = gen.flush_diagnostics()
    if diags:
        print(f"[WARN] Generator produced {len(diags)} diagnostic(s):", file=sys.stderr)
        for d in diags:
            print(f"       - {d}", file=sys.stderr)

    # Write per-file outputs
    outputs = []
    for fout in result["files"]:
        # Skip files that had generator errors — no .cpp emitted
        if fout.get("error"):
            print(f"  [SKIP] {fout['file']} — generator error, no .cpp produced", file=sys.stderr)
            # Still write the header (other files may include it)
            out_dir = args.output_dir
            hdr_path = os.path.join(out_dir, fout["header"])
            os.makedirs(os.path.dirname(hdr_path), exist_ok=True)
            with open(hdr_path, "w") as f:
                f.write(fout["header_source"])
            continue
        # Determine output directory
        if args.inplace:
            base = os.path.splitext(fout["file"])[0]
            src_dir = src_dir_map.get(base, "")
            out_dir = src_dir
            os.makedirs(out_dir, exist_ok=True)
        else:
            out_dir = args.output_dir
        cpp_path = os.path.join(out_dir, fout["file"])
        hdr_path = os.path.join(out_dir, fout["header"])

        os.makedirs(os.path.dirname(cpp_path), exist_ok=True)
        with open(cpp_path, "w") as f:
            f.write(fout["cpp_source"])
        os.makedirs(os.path.dirname(hdr_path), exist_ok=True)
        with open(hdr_path, "w") as f:
            f.write(fout["header_source"])

        outputs.append({
            "file": cpp_path,
            "size": len(fout["cpp_source"]),
        })
        outputs.append({
            "file": hdr_path,
            "size": len(fout["header_source"]),
        })

    # Write shared files
    shared_dir = args.output_dir if not args.inplace else "."
    for fname, content in result["shared"].items():
        fpath = os.path.join(args.output_dir, fname)
        os.makedirs(os.path.dirname(fpath), exist_ok=True)
        with open(fpath, "w") as f:
            f.write(content)
        outputs.append({"file": fpath, "size": len(content)})

    # Generate Fortran module stubs for .mod compilation
    # These are needed when the module is converted to C++ but other Fortran
    # files still reference it via "use module_name".
    module_stubs = {}
    for file_info in parse_result.get("files", []):
        src_path = file_info.get("source_path", file_info.get("path", ""))
        for unit in file_info.get("units", []):
            if unit.get("__type__") == "Module":
                stub_content = _generate_module_stub(unit)
                stub_name = f"{unit['name']}_stub.f90"
                module_stubs[stub_name] = stub_content
                stub_path = os.path.join(args.output_dir, stub_name)
                with open(stub_path, "w") as f:
                    f.write(stub_content)
                outputs.append({"file": stub_path, "size": len(stub_content)})

    generate_result = {
        "step": "generate",
        "module_stubs": module_stubs,
        "outputs": outputs,
        "total_output_size": sum(o["size"] for o in outputs),
    }

    write_json(args.work_dir, "generate.json", generate_result)
    print(f"Generated {len(outputs)} output file(s) in {args.output_dir}/")


if __name__ == "__main__":
    main()
