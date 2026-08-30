"""
Step 6: TRANSPILE — Run the full 40-pass pipeline: parse.json → HIR → CppIR → .cpp/.h.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import sys, os, json, shutil, subprocess

import argparse
from typing import List, Dict
from src.pipeline_utils import read_json, write_json, setup_logging, StepError


def _bundle_runtime(output_dir: str) -> None:
    """Make the generated output self-contained w.r.t. the runtime headers.

    Generated code starts with ``#include "runtime/common.h"`` and relies on
    the compiler seeing a ``runtime/`` directory on its include path.  The
    output directory is always on that path, so exposing ``src/runtime``
    under ``<output_dir>/runtime`` lets the generated ``.cpp``/``.h`` compile
    regardless of any other ``-I`` flags the consumer supplies.  A symlink
    keeps the bundle in sync with ``src/runtime``; on filesystems without
    symlink support the runtime tree is copied instead (build artifacts such
    as precompiled headers, depfiles and object files are omitted).
    """
    runtime_src = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime")
    runtime_dst = os.path.join(output_dir, "runtime")
    if not os.path.isdir(runtime_src):
        return
    if os.path.islink(runtime_dst) or os.path.isdir(runtime_dst):
        return
    os.makedirs(output_dir, exist_ok=True)
    try:
        os.symlink(runtime_src, runtime_dst)
    except OSError:
        import shutil

        def _ignore_build_artifacts(_d, names) -> List[str]:
            return [n for n in names
                    if n.endswith((".gch", ".d", ".o", ".a"))
                    or n == "__pycache__"]

        shutil.copytree(runtime_src, runtime_dst,
                        ignore=_ignore_build_artifacts, symlinks=True)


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


def _collect_module_metadata(parse_result):
    """Collect source paths, parse-ok set, and module stubs from parse_result.

    Returns ``(source_paths, file_parse_ok, module_stubs)``.
    """
    source_paths = []
    file_parse_ok = set()
    module_stubs: Dict[str, str] = {}
    for fi in parse_result.get("files", []):
        sp = fi.get("source_path", "")
        if fi.get("status") == "ok":
            source_paths.append(sp)
            file_parse_ok.add(sp)
        for unit in fi.get("units", []):
            if unit.get("__type__") == "Module":
                stub = _generate_module_stub(unit)
                module_stubs[unit.get("name", "").lower()] = stub
    return source_paths, file_parse_ok, module_stubs

def _write_output_files(emitted, inplace, src_dir_map, output_dir,
                        failed_sources):
    """Write emitted .cpp/.h files; returns (result_files, outputs)."""
    result_files = []
    outputs = []
    for sp, src in emitted.items():
        if sp in failed_sources:
            continue  # failed file → fallback header only (see below)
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
        line_map = src.get("map")
        if line_map:
            p_map = os.path.join(os.path.dirname(p_cpp), f"{base}.map.json")
            with open(p_map, "w") as f:
                json.dump(line_map, f, indent=1)
            outputs.append(p_map)

        result_files.append({
            "file": f"{base}.cpp", "header": f"{base}.h",
            "cpp_source": cpp_src, "header_source": hdr_src,
        })
    return result_files, outputs

def _write_fallback_headers(errors, output_dir, outputs):
    """Write fallback headers for failed files (no .cpp produced)."""
    if not errors:
        return
    from src.steps.step_fallback import _fallback_header, _scan_source, _rel_output_path
    for sp, err in errors:
        print(f"  [WARN] {sp}: {err}", file=sys.stderr)
        rel_base = _rel_output_path(sp)
        hdr_path = os.path.join(output_dir, f"{rel_base}.h")
        os.makedirs(os.path.dirname(hdr_path), exist_ok=True)
        func_names = _scan_source(sp)
        with open(hdr_path, "w") as f:
            f.write(_fallback_header(os.path.basename(sp), func_names))
        outputs.append(hdr_path)
        print(f"  [FAIL] {rel_base}.cpp — generator error, no .cpp produced",
              file=sys.stderr)
    print(f"  [F2C_ERROR] {len(errors)} conversion error(s)", file=sys.stderr)

def _write_shared_headers(shared, output_dir, outputs):
    """Write shared runtime header files."""
    for fname, content in shared.items():
        p = os.path.join(output_dir, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(content); outputs.append(p)

def _write_module_stubs(module_stubs, output_dir, outputs):
    """Write F90 module stubs (generated from AST before pipeline ran)."""
    for mname, stub in module_stubs.items():
        stub_path = os.path.join(output_dir, f"{mname}_stub.f90")
        os.makedirs(os.path.dirname(stub_path), exist_ok=True)
        with open(stub_path, "w") as f: f.write(stub); outputs.append(stub_path)


def _module_stub_flags(fc, int8, real8):
    """Fortran compiler flags for module-stub compilation.

    The ``.mod`` declares the module's INTEGER/REAL kinds, so it must be
    compiled with the same kind flags as the build's Fortran sources or a
    still-Fortran consumer mismatches (e.g. "passed INTEGER(8) to
    INTEGER(4)").  Returns ``(module_dir_flag, flags)``.
    """
    if fc == "ifort":
        flags = (["-i8"] if int8 else []) + (["-r8"] if real8 else [])
        return "-module", flags
    flags = ["-fdefault-integer-8"] if int8 else []
    if real8:
        # gfortran -r8 promotes DOUBLE PRECISION to 16-byte binary128;
        # -fdefault-double-8 keeps it at 8 bytes to match f2c_double
        # (see src/runtime/common.h).
        flags += ["-fdefault-real-8", "-fdefault-double-8"]
    return "-J", flags


def _compile_module_stubs(module_stubs, output_dir, fc, outputs, int8, real8):
    """Compile the generated F90 module stubs into Fortran ``.mod`` files.

    A MODULE that is converted to C++ no longer passes through the Fortran
    compiler, so its ``.mod`` — the declaration form still-Fortran consumers
    read via ``USE`` — would no longer be emitted and every such consumer
    fails to compile ("Cannot open module file ... .mod").  The stub written
    by ``_write_module_stubs`` is the module's Fortran declaration; compiling
    it here keeps the converted unit's output contract complete for Fortran
    consumers (the C++ analogue of the ``.mod`` is the generated ``.h``).

    The ``.mod`` lands next to the stub (``<output_dir>/<mname>.mod``),
    which is on the include path of mixed F/C++ targets consuming deepf2c's
    output directory, so a native Fortran file that ``USE``s the converted
    module resolves it without any build-system rewiring.
    """
    if not module_stubs:
        return
    compiler = shutil.which(fc)
    if compiler is None:
        print(f"  [WARN] {fc} not found on PATH — cannot generate module .mod files",
              file=sys.stderr)
        return
    module_flag, flags = _module_stub_flags(fc, int8, real8)
    for mname in module_stubs:
        stub_path = os.path.join(output_dir, f"{mname}_stub.f90")
        obj_path = os.path.join(output_dir, f"{mname}_stub.o")
        try:
            subprocess.run(
                [compiler, "-c", stub_path] + flags +
                [module_flag, output_dir, "-o", obj_path],
                check=True, capture_output=True, text=True)
        except (OSError, subprocess.CalledProcessError) as e:
            # The stub is a declaration only; a failed compile must not abort
            # the whole conversion — the Fortran consumer will surface the
            # missing .mod at build time with a clearer diagnostic.
            print(f"  [WARN] module stub compile failed for {mname}: {e}",
                  file=sys.stderr)
            continue
        finally:
            if os.path.exists(obj_path):
                os.remove(obj_path)
        mod_path = os.path.join(output_dir, f"{mname}.mod")
        if os.path.exists(mod_path):
            outputs.append(mod_path)

def _run_pipeline_and_report(work_dir, output_dir, parse_result, source_paths,
                             int8, real8, fc, fno_automatic,
                             stop_after=None, pass_filter=None,
                             bisect_limit=None, debug_pipeline=False,
                             source_map=False, dump_ir=False):
    """Run the full pass pipeline and report diagnostics; returns (ctx, dc)."""
    from src.passes.infrastructure import PassContext
    from src.passes.pipeline_def import create_full_pipeline
    from src.diagnostics import SourceMap
    from src.compile_commands import FileCompileFlags
    config = {
        "int_width": 8 if int8 else 4, "real_width": 8 if real8 else 4,
        "name_suffix": "_", "fortran_compiler": fc, "saveall": fno_automatic,
        "source_map": source_map,
    }
    ctx = PassContext.from_config(config)
    ctx.work_dir = work_dir
    ctx.output_dir = output_dir
    ctx.file_flags = {
        fi.get("id"): FileCompileFlags.from_dict(fi.get("flags", {}))
        for fi in parse_result.get("files", [])
        if fi.get("flags")
    }
    pipeline = create_full_pipeline()
    pipeline.stop_after = stop_after
    pipeline.pass_filter = pass_filter
    pipeline.bisect_limit = bisect_limit
    if debug_pipeline:
        pipeline.debug = True
        pipeline.debug_dir = os.path.join(output_dir, "pass_dumps")
        pipeline.dump_ir = dump_ir
    try:
        # fail_fast=False: a per-file lowering/validation failure must not
        # abort the whole batch — EmitPass still runs and emits every file
        # that converted successfully.
        pipeline_result = pipeline.run(ctx, parse_result, fail_fast=False)
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"  [F2C_ERROR] Pipeline crashed: {e}", file=sys.stderr)
        raise StepError(f"Pipeline crashed: {e}") from e

    # parse_result is no longer needed — pipeline has ctx.hir_units
    del parse_result

    dc = pipeline_result.diagnostics
    if dc.has_errors:
        sm = SourceMap(root_dirs=[os.path.dirname(p) for p in source_paths
                                  if os.path.dirname(p)])
        print(dc.report(source=sm), file=sys.stderr)

    n_implicit = sum(len(v) for v in ctx.implicit_types.values())
    n_entries = sum(len(v) for v in ctx.entry_info.values())
    n_symbols = len(ctx.global_symbols)
    print(f"  [HIR] {n_symbols} symbols, {n_implicit} implicit vars, {n_entries} entry points")
    return ctx, dc


def _collect_emitted_and_errors(ctx, source_paths, file_parse_ok):
    """Collect emitted sources, shared headers, and conversion errors."""
    emitted = ctx._emitted
    shared = ctx._shared_headers
    lower_errors = getattr(ctx, "_lower_errors", None) or []
    errors = list(lower_errors)
    # Files that produced no output — log as errors
    for sp in source_paths:
        if sp not in emitted and sp in file_parse_ok:
            errors.append((sp, "no output from pipeline"))
    return emitted, shared, errors


def _init_run(work_dir, output_dir, inplace):
    """Load manifest, build source-dir map, and prepare output directory."""
    manifest = read_json(work_dir, "manifest.json")
    src_dir_map = {}
    for e in manifest.get("files", []):
        base = os.path.splitext(os.path.basename(e.get("path", "")))[0]
        src_dir_map[base] = os.path.dirname(e.get("path", ""))
    if not inplace:
        os.makedirs(output_dir, exist_ok=True)
    _bundle_runtime(output_dir)
    return src_dir_map


def run_transpile(work_dir, output_dir,
                 parse_result=None,
                 int8=False, real8=False,
                 fno_automatic=False, fc="gfortran",
                 inplace=False, stop_after=None, pass_filter=None,
                 bisect_limit=None, debug_pipeline=False,
                 source_map=False, dump_ir=False) -> dict:
    if not hasattr(run_transpile, "_log_setup"):
        setup_logging(work_dir, "step6_transpile")
        run_transpile._log_setup = True

    if parse_result is None: parse_result = read_json(work_dir, "parse.json")
    src_dir_map = _init_run(work_dir, output_dir, inplace)

    # ── Pre-pipeline: collect metadata and generate module stubs ──
    source_paths, file_parse_ok, module_stubs = _collect_module_metadata(
        parse_result)

    ctx, dc = _run_pipeline_and_report(
        work_dir, output_dir, parse_result, source_paths, int8, real8, fc,
        fno_automatic, stop_after=stop_after, pass_filter=pass_filter,
        bisect_limit=bisect_limit, debug_pipeline=debug_pipeline,
        source_map=source_map, dump_ir=dump_ir)

    # ── Emitted source text (already produced by EmitPass in pipeline) ──
    emitted, shared, errors = _collect_emitted_and_errors(
        ctx, source_paths, file_parse_ok)
    # HIR pre-lowering gate errors (H007 name resolution / H008 expression
    # typing) are per-unit integrity failures: never emit a buildable but
    # semantically-wrong .cpp for a unit whose HIR failed the gate.  Each
    # gate diagnostic carries its unit's source file, so only the AFFECTED
    # files fail — other files in the batch keep their per-file independence
    # (audit 3.5; review finding 3).
    gate_by_file = {}
    for d in dc.errors():
        if d.code not in ("H007", "H008"):
            continue
        sp = d.location.file if d.location else ""
        gate_by_file.setdefault(sp, []).append(d.message)
    if gate_by_file:
        for sp, msgs in gate_by_file.items():
            if sp and sp in file_parse_ok:
                errors.append((sp, "HIR gate: " + "; ".join(msgs[:2])))

    # ── Write output files ──
    failed_sources = {sp for sp, _ in errors}
    result_files, outputs = _write_output_files(
        emitted, inplace, src_dir_map, output_dir, failed_sources)

    # ── Per-file fallback: failed files get a header only, no .cpp ──
    _write_fallback_headers(errors, output_dir, outputs)

    # ── Shared headers ──
    _write_shared_headers(shared, output_dir, outputs)

    # ── Module stubs (generated from AST BEFORE pipeline ran) ──
    _write_module_stubs(module_stubs, output_dir, outputs)

    # ── Module .mod files (compile the stubs so still-Fortran consumers of a
    # converted MODULE can resolve it via USE) ──
    _compile_module_stubs(module_stubs, output_dir, fc, outputs, int8, real8)

    result = {"files": result_files, "shared": shared,
              "diagnostics": dc.to_json()}
    write_json(work_dir, "generate.json", result)
    n_ok = len(result_files)
    n_err = len(errors)
    print(f"Generated {n_ok} file(s), {n_err} error(s), {len(outputs)} output(s)")
    return result



def main() -> None:
    p = argparse.ArgumentParser(description="Step 6: Generate C++ code")
    p.add_argument("--work-dir", default=".f2c_work")
    p.add_argument("--output-dir", default=".f2c_output")
    p.add_argument("--inplace", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--int8", action="store_true")
    p.add_argument("--real8", action="store_true")
    p.add_argument("--fno-automatic", action="store_true")
    p.add_argument("--source-map", action="store_true",
                   help="Emit #line source-mapping directives in generated C++")
    p.add_argument("--fc", default="gfortran")
    args = p.parse_args()
    run_transpile(work_dir=args.work_dir, output_dir=args.output_dir,
        int8=args.int8, real8=args.real8,
        fno_automatic=args.fno_automatic, fc=args.fc, inplace=args.inplace,
        source_map=args.source_map)


if __name__ == "__main__":
    main()
