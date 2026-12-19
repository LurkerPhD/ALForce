"""
Step 6: TRANSPILE — Run the full 40-pass pipeline: parse.json → HIR → CppIR → .cpp/.h.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import sys
import os
import json
import shutil

import argparse
from pathlib import Path
from collections.abc import Mapping
from typing import Any, Dict, List, Optional, Set, Tuple
from alforce.pipeline_utils import (
    PipelineError, read_json, write_json, setup_logging, StepError,
    pop_live_parse,
)
from alforce.diagnostics import (DiagnosticCollector, E_CODEGEN_TYPE,
                             E_PARSE_UNSUPPORTED)
from alforce.output_layout import assign_dirs
from alforce.passes.infrastructure import PassContext


def _bundle_runtime(output_dir: str, copy_runtime: bool = False) -> None:
    """Make the generated output self-contained w.r.t. the runtime headers.

    Generated code starts with ``#include "runtime/common.h"`` and relies on
    the compiler seeing a ``runtime/`` directory on its include path.  The
    output directory is always on that path, so exposing ``src/runtime``
    under ``<output_dir>/runtime`` lets the generated ``.cpp``/``.h`` compile
    regardless of any other ``-I`` flags the consumer supplies.  Inside a
    source checkout a symlink keeps the bundle in sync with ``src/runtime``;
    inside an installed wheel (``site-packages``/``dist-packages``) or when
    ``copy_runtime=True`` (or on filesystems without symlink support), only the
    ``*.h`` headers are copied so ``<output_dir>`` is self-contained and
    portable.
    """
    runtime_src = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime")
    runtime_dst = os.path.join(output_dir, "runtime")
    if not os.path.isdir(runtime_src):
        raise StepError(
            f"Runtime header directory not found: {runtime_src}",
            step="transpile",
        )
    should_copy = copy_runtime or any(
        part in ("site-packages", "dist-packages")
        for part in Path(runtime_src).resolve().parts
    )
    if not should_copy:
        if os.path.islink(runtime_dst) or os.path.isdir(runtime_dst):
            return
        os.makedirs(output_dir, exist_ok=True)
        try:
            os.symlink(runtime_src, runtime_dst)
            return
        except OSError:
            pass

    if os.path.islink(runtime_dst):
        os.unlink(runtime_dst)
    os.makedirs(output_dir, exist_ok=True)

    def _ignore_non_headers(_d: str, names: List[str]) -> List[str]:
        return [
            n for n in names
            if n.endswith((".gch", ".d", ".o", ".a", ".md"))
            or n == "__pycache__"
        ]

    shutil.copytree(
        runtime_src,
        runtime_dst,
        ignore=_ignore_non_headers,
        symlinks=False,
        dirs_exist_ok=True,
    )


def _write_output_files(emitted: dict, inplace: bool, src_dir_map: dict,
                        output_dir: str,
                        failed_sources: Set[str],
                        subdirs: Mapping[Path, str]
                        ) -> Tuple[List[dict], List[str]]:
    """Write emitted .cpp/.h files; returns (result_files, outputs).

    Each file goes to the directory :func:`src.output_layout.stem_key`
    names for it — the source's path below the root of its own tree.  The
    driver's state keys are spelled the same way, so a file is written where
    the key says it is and the ``cpp_candidates`` filing step has nothing to
    move.

    Writing flat instead is *lossy*, not merely unsorted: the output name
    carries no directory, so two same-named sources in different directories
    claim one path and the last writer wins.  LAPACK has 96 such basenames
    (238 files), and the loser's ``.cpp``/``.h`` simply never existed.
    """
    result_files = []
    outputs = []
    for sp, src in emitted.items():
        if sp in failed_sources:
            continue  # failed file → fallback header only (see below)
        base = os.path.splitext(os.path.basename(sp))[0]
        cpp_src, hdr_src = src["cpp"], src["h"]

        if not inplace:
            # ``assign_dirs`` keys by resolved Path; ``sp`` is the spelling
            # the parse step recorded, so resolve before looking up.
            d = subdirs.get(Path(sp).resolve(), "")
            out_sub = os.path.join(output_dir, d) if d else output_dir
            os.makedirs(out_sub, exist_ok=True)
            p_cpp = os.path.join(out_sub, f"{base}.cpp")
            p_h = os.path.join(out_sub, f"{base}.h")
        else:
            p_cpp = os.path.join(src_dir_map.get(base, ""), f"{base}.cpp")
            p_h = os.path.join(src_dir_map.get(base, ""), f"{base}.h")

        with open(p_cpp, "w", encoding="utf-8",
                  errors="surrogateescape") as f:
            f.write(cpp_src)
            outputs.append(p_cpp)
        with open(p_h, "w", encoding="utf-8",
                  errors="surrogateescape") as f:
            f.write(hdr_src)
            outputs.append(p_h)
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

def _write_fallback_headers(errors: list, output_dir: str,
                            outputs: List[str],
                            tree_roots: Optional[List[str]] = None) -> None:
    """Write fallback headers for failed files (no .cpp produced)."""
    if not errors:
        return
    from alforce.steps.step_fallback import _fallback_header, _scan_source, _rel_output_path
    for sp, err in errors:
        print(f"  [WARN] {sp}: {err}", file=sys.stderr)
        rel_base = _rel_output_path(sp, tree_roots)
        hdr_path = os.path.join(output_dir, f"{rel_base}.h")
        os.makedirs(os.path.dirname(hdr_path), exist_ok=True)
        func_names = _scan_source(sp)
        with open(hdr_path, "w", encoding="utf-8",
                  errors="surrogateescape") as f:
            f.write(_fallback_header(os.path.basename(sp), func_names))
        outputs.append(hdr_path)
        print(f"  [FAIL] {rel_base}.cpp — generator error, no .cpp produced",
              file=sys.stderr)
    print(f"  [F2C_ERROR] {len(errors)} conversion error(s)", file=sys.stderr)

def _write_shared_headers(shared: dict, output_dir: str,
                          outputs: List[str]) -> None:
    """Write shared runtime header files."""
    for fname, content in shared.items():
        p = os.path.join(output_dir, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8",
                  errors="surrogateescape") as f:
            f.write(content)
            outputs.append(p)

def _run_pipeline_and_report(work_dir: str, output_dir: str, parse_result: dict,
                             source_paths: List[str],
                             int8: bool, real8: bool, fc: str,
                             fno_automatic: bool,
                             finit_local_zero: bool = False,
                             stop_after: Optional[str] = None,
                             pass_filter: Optional[str] = None,
                             bisect_limit: Optional[int] = None,
                             debug_pipeline: bool = False,
                             source_map: bool = False, dump_ir: bool = False,
                             tree_roots: Optional[List[str]] = None,
                             live_source_programs: Optional[Dict[str, Any]] = None,
                             mod_dirs: Optional[List[str]] = None,
                             mod_out_dir: Optional[str] = None,
                             preloaded_f2cmod_paths: Optional[List[str]] = None,
                             session_has_program_override: Optional[bool] = None,
                             ) -> Tuple[PassContext, DiagnosticCollector]:
    """Run the full pass pipeline and report diagnostics; returns (ctx, dc)."""
    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline
    from alforce.diagnostics import SourceMap
    from alforce.compile_commands import FileCompileFlags
    config = {
        "int_width": 8 if int8 else 4, "real_width": 8 if real8 else 4,
        "name_suffix": "_", "fortran_compiler": fc, "saveall": fno_automatic,
        "finit_local_zero": finit_local_zero,
        "source_map": source_map,
    }
    ctx = PassContext.from_config(config)
    ctx.work_dir = work_dir
    ctx.output_dir = output_dir
    ctx.tree_roots = [str(r) for r in (tree_roots or [])]
    ctx.mod_dirs = tuple(str(d) for d in (mod_dirs or ()) if d)
    ctx.mod_out_dir = mod_out_dir
    from alforce.parser.source_parse import parse_file_to_source_program

    ctx.preloaded_f2cmod_paths = tuple(str(p) for p in (preloaded_f2cmod_paths or ()) if p)
    ctx.session_has_program_override = session_has_program_override
    ctx.external_module_loader = parse_file_to_source_program
    # Native modules supply interfaces but do not own generated output paths.
    ctx.generated_output_dirs = assign_dirs(map(Path, source_paths), ctx.tree_roots)
    if live_source_programs:
        ctx._live_source_programs = live_source_programs
        ctx._prevalidated_source_programs.update(id(sp) for sp in live_source_programs.values())
    ctx.file_flags = {
        fi.get("id"): FileCompileFlags.from_dict(fi.get("flags", {}))
        for fi in parse_result.get("files", [])
        if fi.get("flags")
    }
    pipeline = create_full_pipeline()
    pipeline.stop_after = stop_after
    pipeline.pass_filter = pass_filter
    pipeline.bisect_limit = bisect_limit
    # Pass-level timing, off unless asked for.  Read from the environment
    # rather than threaded through the CLI: the callers that need it most
    # (the e2e and edd paths) build this pipeline deep inside their own
    # machinery and have no argument to pass.  ``F2C_TIME_PASSES=1``.
    pipeline.time_passes = os.environ.get('F2C_TIME_PASSES', '') not in ('', '0')
    pipeline.release_intermediate_ir = not (
        debug_pipeline or stop_after or pass_filter or bisect_limit is not None
    )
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

    bp = ctx.bound_program
    if bp is not None:
        n_entities, n_nodes, n_storage = len(bp.entities), len(bp.nodes), len(bp.storage)
    else:
        n_entities, n_nodes, n_storage = getattr(ctx, "_bound_stats", (0, 0, 0))
    print(f"  [HIR] {n_entities} entities, {n_nodes} nodes, {n_storage} storage plans")
    return ctx, dc


def _collect_emitted_and_errors(ctx: PassContext, source_paths: List[str],
                               file_parse_ok: Set[str]
                               ) -> Tuple[dict, dict, list]:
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


def _init_run(work_dir: str, output_dir: str, inplace: bool,
              copy_runtime: bool = False) -> Dict[str, str]:
    """Load manifest, build source-dir map, and prepare output directory."""
    manifest = read_json(work_dir, "manifest.json")
    src_dir_map = {}
    for e in manifest.get("files", []):
        base = os.path.splitext(os.path.basename(e.get("path", "")))[0]
        src_dir_map[base] = os.path.dirname(e.get("path", ""))
    if not inplace:
        os.makedirs(output_dir, exist_ok=True)
    _bundle_runtime(output_dir, copy_runtime=copy_runtime)
    return src_dir_map


# Idempotence latch for run_transpile's logging setup.  A module-level flag,
# not an attribute set on the function: ``run_transpile`` is a plain
# ``def``, so the type of the function object never admits an arbitrary
# attribute (mypy: no attribute "_log_setup").  The name is preserved for
# anyone reaching for ``run_transpile._log_setup``.
_RUN_TRANSPILE_LOG_SETUP = False


def run_transpile(work_dir: str, output_dir: str,
                 parse_result: Optional[dict] = None,
                 int8: bool = False, real8: bool = False,
                 fno_automatic: bool = False, finit_local_zero: bool = False,
                 fc: str = "gfortran",
                 inplace: bool = False, stop_after: Optional[str] = None,
                 pass_filter: Optional[str] = None,
                 bisect_limit: Optional[int] = None,
                 debug_pipeline: bool = False,
                 source_map: bool = False, dump_ir: bool = False,
                 tree_roots: Optional[List[str]] = None,
                 live_source_programs: Optional[Dict[str, Any]] = None,
                 mod_dirs: Optional[List[str]] = None,
                 mod_out_dir: Optional[str] = None,
                 preloaded_f2cmod_paths: Optional[List[str]] = None,
                 session_has_program_override: Optional[bool] = None,
                 write_shared_headers: bool = True,
                 copy_runtime: bool = False) -> dict:
    global _RUN_TRANSPILE_LOG_SETUP
    if not _RUN_TRANSPILE_LOG_SETUP:
        setup_logging(work_dir, "step6_transpile")
        _RUN_TRANSPILE_LOG_SETUP = True

    handoff = pop_live_parse(work_dir)
    if handoff is not None:
        handoff_parse, handoff_progs = handoff
        if parse_result is None:
            parse_result = handoff_parse
        if live_source_programs is None:
            live_source_programs = handoff_progs
    if parse_result is None:
        parse_result = read_json(work_dir, "parse.json")
    for fi in parse_result.get("files", []):
        if fi.get("status", "ok") != "ok":
            continue
        fid = str(fi.get("id", ""))
        has_live = bool(live_source_programs and fid and fid in live_source_programs)
        if not has_live and "source_program" not in fi:
            raise PipelineError(
                "In-memory SourceProgram is not available (on-disk source "
                "checkpoints are disabled); run the pipeline from the beginning "
                "without --from-step",
                step="transpile",
            )
    src_dir_map = _init_run(work_dir, output_dir, inplace, copy_runtime=copy_runtime)

    # Collect the parsed files' source paths (used by the pipeline and by
    # the emitted/error accounting below).
    source_paths = []
    file_parse_ok = set()
    for fi in parse_result.get("files", []):
        sp = fi.get("source_path", "")
        if sp:
            source_paths.append(sp)
        if fi.get("status") == "ok" and sp:
            file_parse_ok.add(sp)


    ctx, dc = _run_pipeline_and_report(
        work_dir, output_dir, parse_result, source_paths, int8, real8, fc,
        fno_automatic, stop_after=stop_after, pass_filter=pass_filter,
        finit_local_zero=finit_local_zero,
        bisect_limit=bisect_limit, debug_pipeline=debug_pipeline,
        source_map=source_map, dump_ir=dump_ir, tree_roots=tree_roots,
        live_source_programs=live_source_programs,
        mod_dirs=mod_dirs, mod_out_dir=mod_out_dir,
        preloaded_f2cmod_paths=preloaded_f2cmod_paths,
        session_has_program_override=session_has_program_override)

    # ── Emitted source text (already produced by EmitPass in pipeline) ──
    emitted, shared, errors = _collect_emitted_and_errors(
        ctx, source_paths, file_parse_ok)
    # HIR pre-lowering gate errors (H007 name resolution / H008 expression
    # typing) are per-unit integrity failures: never emit a buildable but
    # semantically-wrong .cpp for a unit whose HIR failed the gate.  Each
    # gate diagnostic carries its unit's source file, so only the AFFECTED
    # files fail — other files in the batch keep their per-file independence
    # (audit 3.5; review finding 3).
    #
    # E040 (type resolution) joins them for the same reason: a codegen-level
    # type failure means the emitted .cpp cannot be valid, so emitting it
    # would turn "cannot compile" into an apparent success (audit 19-2).
    gate_by_file: Dict[str, List[str]] = {}
    gate_prefix: Dict[str, str] = {}
    for d in dc.errors():
        if d.code not in ("H007", "H008", E_CODEGEN_TYPE):
            continue
        sp = d.location.file if d.location else ""
        # Keep the historical prefix for the HIR gate codes so existing
        # messages are unchanged; a type-resolution failure names itself by
        # its code in the diagnostic report, so it needs no prefix.
        prefix = "" if d.code == E_CODEGEN_TYPE else "HIR gate: "
        gate_by_file.setdefault(sp, []).append(d.message)
        gate_prefix[sp] = prefix
    if gate_by_file:
        for sp, msgs in gate_by_file.items():
            if sp and sp in file_parse_ok:
                errors.append((sp, gate_prefix[sp] + "; ".join(msgs[:2])))

    # A parse-stage E012 ("unsupported syntax construct") fails THAT file's
    # conversion for the same reason: the parser refused a construct it could
    # not translate, and the ordinary ParseError recovery DROPS the unit it
    # sat in — so the .cpp that would come out of this file is missing a
    # whole unit (measured on gap_dg_implicit_12: the module was dropped and
    # its implicitly-typed names were emitted as bare ``f2c_r4``).  A missing
    # unit is a silent fallback, so the file must not be emitted.  This is
    # the only reader of parse.json's per-file diagnostics — the parser's own
    # channel, which the pipeline's DiagnosticCollector never sees — and it
    # gates on E012 ALONE: E010/E011 are ordinary syntax errors, and
    # tests/e2e_multi's deliberately-broken fixtures (broken.f / bad.f) rely
    # on the fallback path that keeps those files out of the build.
    parse_unsupported: Dict[str, List[str]] = {}
    for fi in parse_result.get("files", []):
        sp = fi.get("source_path", "")
        if not sp:
            continue
        for d in fi.get("diagnostics") or []:
            if d.get("code") != E_PARSE_UNSUPPORTED \
                    or d.get("severity") != "error":
                continue
            parse_unsupported.setdefault(sp, []).append(d.get("message", ""))
    for sp, msgs in parse_unsupported.items():
        if sp in file_parse_ok:
            errors.append((sp, "; ".join(m for m in msgs[:2] if m)))

    # ── Write output files ──
    failed_sources = {sp for sp, _ in errors}
    subdirs = ctx.generated_output_dirs or {}
    result_files, outputs = _write_output_files(
        emitted, inplace, src_dir_map, output_dir, failed_sources, subdirs)

    # ── Per-file fallback: failed files get a header only, no .cpp ──
    _write_fallback_headers(errors, output_dir, outputs, tree_roots)

    # ── Shared headers ──
    if write_shared_headers:
        _write_shared_headers(shared, output_dir, outputs)


    common_blocks_meta = [
        {"name": cb.name, "cpp_name": cb.cpp_name, "size": cb.size}
        for cb in (getattr(ctx, "_common_blocks", None) or ())
    ]
    result = {
        "files": result_files,
        "shared": shared,
        "common_blocks": common_blocks_meta,
        "diagnostics": dc.to_json(),
    }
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
    p.add_argument("--finit-local-zero", action="store_true")
    p.add_argument("--source-map", action="store_true",
                   help="Emit #line source-mapping directives in generated C++")
    p.add_argument("--copy-runtime", action="store_true",
                   help="Copy runtime/*.h into <output-dir>/runtime instead of symlinking")
    p.add_argument("--fc", default="gfortran")
    p.add_argument("--tree-root", action="append", default=[],
                   help="Root of a source tree; each generated file keeps its "
                        "path below the root that contains it (repeatable)")
    p.add_argument("--mod-dir", action="append", default=[],
                   help="Directory to search for .f2cmod interface files (repeatable)")
    p.add_argument("--mod-out-dir", default=None,
                   help="Directory where emitted .f2cmod interface files are written")
    args = p.parse_args()
    mod_dirs = args.mod_dir or None
    mod_out_dir = args.mod_out_dir or (mod_dirs[0] if mod_dirs else None)
    run_transpile(work_dir=args.work_dir, output_dir=args.output_dir,
        int8=args.int8, real8=args.real8,
        fno_automatic=args.fno_automatic, finit_local_zero=args.finit_local_zero,
        fc=args.fc, inplace=args.inplace,
        source_map=args.source_map,
        tree_roots=args.tree_root or None,
        mod_dirs=mod_dirs,
        mod_out_dir=mod_out_dir,
        copy_runtime=args.copy_runtime)


if __name__ == "__main__":
    main()
