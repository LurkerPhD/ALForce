"""
Step 6: TRANSPILE — Run the full 28-pass pipeline: parse.json → HIR → CppIR → .cpp/.h.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import sys, os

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


def run_transpile(work_dir, output_dir,
                 parse_result=None,
                 int8=False, real8=False,
                 fno_automatic=False, fc="gfortran",
                 inplace=False):
    if not hasattr(run_transpile, "_log_setup"):
        setup_logging(work_dir, "step6_transpile")
        run_transpile._log_setup = True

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

    from src.passes.infrastructure import PassContext
    from src.passes.pipeline_def import create_full_pipeline
    from src.diagnostics import DiagnosticCollector

    # ── Run full 28-pass pipeline: parse.json → C++ source text ──
    ctx = PassContext.from_config(config)
    ctx.work_dir = work_dir
    ctx.output_dir = output_dir
    pipeline = create_full_pipeline()
    try:
        pipeline_result = pipeline.run(ctx, parse_result)
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"  [F2C_ERROR] Pipeline crashed: {e}", file=sys.stderr)
        # Ensure a non-empty error list so the error path below fires
        errors = [(sp, str(e)) for sp in {finfo.get("source_path", "")
                  for finfo in parse_result.get("files", [])
                  if finfo.get("status") == "ok"}] or [("<pipeline>", str(e))]
        # Still attempt to collect any emitted output
        emitted = getattr(ctx, '_emitted', {})
        shared = getattr(ctx, '_shared_headers', {})
        # Print error summary and exit
        for sp, err in errors:
            print(f"  [WARN] {sp}: {err}", file=sys.stderr)
        print(f"  [F2C_ERROR] {len(errors)} conversion error(s)", file=sys.stderr)
        sys.exit(1)

    dc = pipeline_result.diagnostics
    if dc.has_errors:
        print(f"  [WARN] Pipeline: {dc.error_count} error(s), {dc.warning_count} warning(s)",
              file=sys.stderr)

    n_implicit = sum(len(v) for v in getattr(ctx, 'implicit_types', {}).values())
    n_entries = sum(len(v) for v in getattr(ctx, 'entry_info', {}).values())
    n_symbols = len(getattr(ctx, 'global_symbols', {}))
    print(f"  [HIR] {n_symbols} symbols, {n_implicit} implicit vars, {n_entries} entry points")

    # ── Emitted source text (already produced by EmitPass in pipeline) ──
    emitted = getattr(ctx, '_emitted', {})
    shared = getattr(ctx, '_shared_headers', {})
    lower_errors = getattr(ctx, '_lower_errors', [])
    errors = list(lower_errors)

    # Files that produced no output — log as errors
    for finfo in parse_result.get("files", []):
        if finfo.get("status") != "ok":
            continue
        sp = finfo.get("source_path", "")
        base = os.path.splitext(os.path.basename(sp))[0]
        if sp not in emitted:
            errors.append((sp, "no output from pipeline"))

    if errors:
        for sp, err in errors:
            print(f"  [WARN] {sp}: {err}", file=sys.stderr)
        # Propagate failure to build system: exit non-zero so
        # CMake/Ninja correctly marks the convert step as FAILED
        # and _todo_parse_build_status classifies it as fail_f2c.
        print(f"  [F2C_ERROR] {len(errors)} conversion error(s)", file=sys.stderr)
        sys.exit(1)

    # ── Write output files ──
    result_files = []
    outputs = []
    for sp, src in emitted.items():
        base = os.path.splitext(os.path.basename(sp))[0]
        cpp_src, hdr_src = src["cpp"], src["h"]

        if not inplace:
            os.makedirs(os.path.join(output_dir, os.path.dirname(base)), exist_ok=True)
            p_cpp = os.path.join(output_dir, f"{base}.cpp")
            p_h = os.path.join(output_dir, f"{base}.h")
        else:
            p_cpp = os.path.join(src_dir_map.get(base, ""), f"{base}.cpp")
            p_h = os.path.join(src_dir_map.get(base, ""), f"{base}.h")

        with open(p_cpp, "w") as f: f.write(cpp_src); outputs.append(p_cpp)
        with open(p_h, "w") as f: f.write(hdr_src); outputs.append(p_h)

        result_files.append({
            "file": f"{base}.cpp", "header": f"{base}.h",
            "cpp_source": cpp_src, "header_source": hdr_src,
        })

    # ── Shared headers ──
    for fname, content in shared.items():
        p = os.path.join(output_dir, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(content); outputs.append(p)

    # ── Module stubs (Fortran modules not yet converted by deepf2c) ──
    for fi in parse_result.get("files", []):
        for unit in fi.get("units", []):
            if unit.get("__type__") == "Module":
                stub = _generate_module_stub(unit)
                stub_path = os.path.join(output_dir, f"{unit['name']}_stub.f90")
                os.makedirs(os.path.dirname(stub_path), exist_ok=True)
                with open(stub_path, "w") as f: f.write(stub); outputs.append(stub_path)

    result = {"files": result_files, "shared": shared,
              "diagnostics": dc.to_json()}
    write_json(work_dir, "generate.json", result)
    n_ok = len(result_files)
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
    run_transpile(work_dir=args.work_dir, output_dir=args.output_dir,
        int8=args.int8, real8=args.real8,
        fno_automatic=args.fno_automatic, fc=args.fc, inplace=args.inplace)


if __name__ == "__main__":
    main()
