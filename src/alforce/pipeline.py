#!/usr/bin/env python3
"""
ALForce — Fortran to C++ Transpiler Pipeline Scheduler.

PYTHONPATH is set by the entry point (``run_pipeline.py``) so that
``src.*`` imports resolve without per-file ``sys.path.insert`` hacks.
Subprocesses inherit ``PYTHONPATH`` from the parent environment.
"""
import sys
import os

import argparse
import glob
import hashlib
import inspect
import json
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from alforce import __version__
from alforce.build_hint import (
    analyze_generated_cpp,
    collect_emitted_cpp_files,
    format_compile_hint,
    write_cmakelists,
)
from alforce.compile_commands import FORTRAN_EXTS
from alforce.pipeline_utils import (
    check_step_done, get_completed_steps, get_next_step,
    load_config, scan_project, load_manifest,
    is_manifest, PipelineError, StepError, ConfigError,
    clear_live_handoffs, read_json,
)


STEPS = [
    ("discover",   "alforce.steps.step1_discover"),
    ("survey",     "alforce.steps.step_survey"),
    ("preproc",    "alforce.steps.step2_preproc"),
    ("parse",      "alforce.steps.step3_parse"),
    ("fallback",   "alforce.steps.step_fallback"),
    ("transpile",  "alforce.steps.step6_transpile"),
    ("package",    "alforce.steps.step7_package"),
]

STEP_INDEX = {name: i for i, (name, _) in enumerate(STEPS)}

# Determine the package directory (src/alforce in checkout, site-packages/alforce in wheel)
_PKG_DIR = os.path.dirname(os.path.abspath(__file__))
_STEP_SCRIPTS = {
    "discover":   os.path.join(_PKG_DIR, "steps", "step1_discover.py"),
    "survey":     os.path.join(_PKG_DIR, "steps", "step_survey.py"),
    "preproc":    os.path.join(_PKG_DIR, "steps", "step2_preproc.py"),
    "parse":      os.path.join(_PKG_DIR, "steps", "step3_parse.py"),
    "fallback":   os.path.join(_PKG_DIR, "steps", "step_fallback.py"),
    "transpile":  os.path.join(_PKG_DIR, "steps", "step6_transpile.py"),
    "package":    os.path.join(_PKG_DIR, "steps", "step7_package.py"),
}


# In-memory step runners (avoid subprocess serialization).  A step that runs
# in-process always names BOTH its module and its entry function; the
# annotation states that, so the lookup below cannot yield a half-filled pair.
_IN_PROCESS_STEPS: Dict[str, Tuple[str, str]] = {
    "discover":  ("alforce.steps.step1_discover", "run_discover"),
    "survey":    ("alforce.steps.step_survey", "run_survey"),
    "preproc":   ("alforce.steps.step2_preproc", "run_preproc"),
    "parse":     ("alforce.steps.step3_parse", "run_parse"),
    "fallback":  ("alforce.steps.step_fallback", "run_fallback"),
    "transpile": ("alforce.steps.step6_transpile", "run_transpile"),
    "package":   ("alforce.steps.step7_package", "run_package"),
}

# In-process pass-through results keyed by (work_dir, step_name).  Adjacent
# in-process steps share the dict representation directly instead of re-reading
# multi-MB JSON checkpoints from disk (checkpoints are still written).
_IN_PROCESS_RESULTS: dict = {}


def _import_step_function(step_name: str) -> Optional[Callable]:
    """Import and return the run_* function for an in-process step."""
    entry = _IN_PROCESS_STEPS.get(step_name)
    if entry is None:
        return None
    module_path, func_name = entry
    import importlib
    module = importlib.import_module(module_path)
    return getattr(module, func_name)


_IN_PROCESS_MODELS: Dict[Tuple[str, str], Any] = {}


def run_step(step_name: str, script: str, work_dir: str,
             paths: Optional[List[str]] = None,
             config_path: Optional[str] = None, output_dir: str = ".f2c_output",
             force: bool = False,
             int8: bool = False, real8: bool = False,
             fno_automatic: bool = False,
             finit_local_zero: bool = False,
             fc: str = "gfortran", include_dirs: Optional[List[str]] = None,
             compile_commands: Optional[str] = None,
             tree_roots: Optional[List[str]] = None,
             compile_commands_tree_root: Optional[str] = None,
             compile_commands_corpus_root: Optional[str] = None,
             abi: Optional[Tuple[int, int]] = None,
             quiet: bool = False, inplace: bool = False,
             stop_after: Optional[str] = None,
             pass_filter: Optional[str] = None,
             bisect_limit: Optional[int] = None,
             debug_pipeline: bool = False,
             source_map: bool = False,
             dump_ir: bool = False,
             defer_preproc_models: bool = False,
             mod_dirs: Optional[List[str]] = None,
             mod_out_dir: Optional[str] = None,
             preloaded_f2cmod_paths: Optional[List[str]] = None,
             session_has_program_override: Optional[bool] = None,
             write_shared_headers: bool = True,
             copy_runtime: bool = False) -> Optional[dict]:
    """Run a single pipeline step -- in-process when possible, subprocess otherwise."""
    step_fn = _import_step_function(step_name)
    if step_fn is not None:
        if not quiet:
            print(f"[RUN ] {step_name} (in-process)")
        kwargs: Dict[str, Any] = {"work_dir": work_dir}
        if step_name == "discover":
            kwargs["paths"] = paths
            kwargs["config_path"] = config_path
            kwargs["compile_commands"] = compile_commands
            kwargs["compile_commands_tree_root"] = compile_commands_tree_root
            kwargs["compile_commands_corpus_root"] = compile_commands_corpus_root
            if abi is not None:
                kwargs["abi"] = abi
            kwargs["force"] = force
        elif step_name == "survey":
            kwargs["paths"] = paths
            kwargs["config_path"] = config_path
            kwargs["force"] = force
        elif step_name == "package":
            kwargs["output_dir"] = output_dir
            kwargs["force"] = force
        elif step_name == "preproc":
            kwargs["include_dirs"] = include_dirs
            kwargs["fc"] = fc
            kwargs["force"] = force
            live_preproc: Dict[str, Any] = {}
            kwargs["live_models_out"] = live_preproc
            if defer_preproc_models and "defer_models" in inspect.signature(step_fn).parameters:
                kwargs["defer_models"] = True
        elif step_name == "parse":
            pre_res = _IN_PROCESS_RESULTS.pop((work_dir, "preproc"), None)
            pre_models = _IN_PROCESS_MODELS.pop((work_dir, "preproc"), None)
            # External harnesses (e.g. build_impact_index) wrap run_parse with
            # a 3-argument lambda and rely on stash/pop via pipeline_utils.
            if "live_preproc_models" in inspect.signature(step_fn).parameters:
                kwargs["preproc_result"] = pre_res
                kwargs["live_preproc_models"] = pre_models
                live_parse: Dict[str, Any] = {}
                kwargs["live_source_programs_out"] = live_parse
            else:
                kwargs["force"] = force
        elif step_name == "fallback":
            kwargs["output_dir"] = output_dir
            kwargs["tree_roots"] = tree_roots
            kwargs["parse_result"] = _IN_PROCESS_RESULTS.get((work_dir, "parse"))
        elif step_name == "transpile":
            kwargs["output_dir"] = output_dir
            kwargs["int8"] = int8
            kwargs["real8"] = real8
            kwargs["fno_automatic"] = fno_automatic
            kwargs["finit_local_zero"] = finit_local_zero
            kwargs["fc"] = fc
            kwargs["inplace"] = inplace
            kwargs["stop_after"] = stop_after
            kwargs["pass_filter"] = pass_filter
            kwargs["bisect_limit"] = bisect_limit
            kwargs["debug_pipeline"] = debug_pipeline
            kwargs["source_map"] = source_map
            kwargs["dump_ir"] = dump_ir
            kwargs["tree_roots"] = tree_roots
            kwargs["mod_dirs"] = mod_dirs
            kwargs["mod_out_dir"] = mod_out_dir
            kwargs["preloaded_f2cmod_paths"] = preloaded_f2cmod_paths
            kwargs["session_has_program_override"] = session_has_program_override
            kwargs["write_shared_headers"] = write_shared_headers
            kwargs["copy_runtime"] = copy_runtime
            # Skip re-reading parse.json when run_parse produced it in-process.
            kwargs["parse_result"] = _IN_PROCESS_RESULTS.pop((work_dir, "parse"), None)
            kwargs["live_source_programs"] = _IN_PROCESS_MODELS.pop((work_dir, "parse"), None)
        result = step_fn(**kwargs)
        if step_name == "preproc":
            _IN_PROCESS_MODELS[(work_dir, "preproc")] = kwargs["live_models_out"]
        elif step_name == "parse" and "live_source_programs_out" in kwargs:
            _IN_PROCESS_MODELS[(work_dir, "parse")] = kwargs["live_source_programs_out"]
        if step_name in ("preproc", "parse"):
            _IN_PROCESS_RESULTS[(work_dir, step_name)] = result
        if not quiet:
            print(f"[DONE] {step_name}")
        return result

    cmd = _build_step_cmd(step_name, script, work_dir, paths, config_path,
                          output_dir, include_dirs, fc, int8, real8,
                          fno_automatic, finit_local_zero, inplace, force,
                          compile_commands, tree_roots,
                          source_map,
                          compile_commands_tree_root,
                          compile_commands_corpus_root,
                          mod_dirs=mod_dirs,
                          mod_out_dir=mod_out_dir,
                          copy_runtime=copy_runtime)

    if not quiet:
        print(f"[RUN ] {step_name} — {os.path.basename(cmd[1])}")
    stdout_val = subprocess.DEVNULL if quiet else None
    # Ensure subprocess inherits PYTHONPATH so `alforce.*` imports resolve
    env = os.environ.copy()
    pkg_parent = os.path.dirname(_PKG_DIR)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pkg_parent}{os.pathsep}{existing}" if existing else pkg_parent
    result = subprocess.run(cmd, cwd=os.getcwd(), stdout=stdout_val, stderr=stdout_val, env=env)
    if result.returncode != 0:
        if not quiet:
            print(f"[FAIL] {step_name} exited with code {result.returncode}")
        raise StepError(f"{step_name} failed with code {result.returncode}", step=step_name, code=result.returncode)
    if not quiet:
        print(f"[DONE] {step_name}")
    return None  # subprocess path: no in-memory result to hand back


def _build_step_cmd(step_name: str, script: str, work_dir: str,
                    paths: Optional[List[str]], config_path: Optional[str],
                    output_dir: str, include_dirs: Optional[List[str]], fc: str,
                    int8: bool, real8: bool, fno_automatic: bool,
                    finit_local_zero: bool,
                    inplace: bool, force: bool,
                    compile_commands: Optional[str] = None,
                    tree_roots: Optional[List[str]] = None,
                    source_map: bool = False,
                    compile_commands_tree_root: Optional[str] = None,
                    compile_commands_corpus_root: Optional[str] = None,
                    mod_dirs: Optional[List[str]] = None,
                    mod_out_dir: Optional[str] = None,
                    copy_runtime: bool = False,
                    ) -> List[str]:
    """Build the subprocess command for an external pipeline step.

    *paths* and *include_dirs* are optional-only in callers that do not need
    them (``--paths`` for discover, ``--include-dir`` for preproc); the body
    treats both as "no flags to add" when they are empty.

    ``compile_commands_tree_root`` / ``..._corpus_root`` are what the file
    named by ``--compile-commands`` means by ``${TREE}`` / ``${CORPUS}`` —
    NOT the emitter's ``tree_roots``, which say where a generated file LANDS.
    """
    script_path = _STEP_SCRIPTS.get(step_name, script)
    cmd = [sys.executable, script_path, "--work-dir", work_dir]
    if paths and step_name == "discover":
        cmd.extend(["--paths"] + paths)
    if config_path:
        cmd.extend(["--config", config_path])
    if step_name == "discover" and compile_commands:
        cmd.extend(["--compile-commands", compile_commands])
        if compile_commands_tree_root:
            cmd.extend(["--compile-commands-tree-root",
                        str(compile_commands_tree_root)])
        if compile_commands_corpus_root:
            cmd.extend(["--compile-commands-corpus-root",
                        str(compile_commands_corpus_root)])
    if step_name == "preproc":
        for d in include_dirs or []:
            cmd.extend(["--include-dir", d])
        cmd.extend(["--fc", fc])
    if step_name == "transpile":
        cmd.extend(["--output-dir", output_dir])
        cmd.extend(["--fc", fc])
        # Tree roots are data the emitter consumes; how they were found (a
        # compile database, declared source dirs) is the caller's business.
        for root in tree_roots or []:
            cmd.extend(["--tree-root", str(root)])
        if int8:
            cmd.append("--int8")
        if real8:
            cmd.append("--real8")
        if fno_automatic:
            cmd.append("--fno-automatic")
        if finit_local_zero:
            cmd.append("--finit-local-zero")
        if inplace:
            cmd.append("--inplace")
        if source_map:
            cmd.append("--source-map")
        if copy_runtime:
            cmd.append("--copy-runtime")
        for mdir in mod_dirs or []:
            cmd.extend(["--mod-dir", str(mdir)])
        if mod_out_dir:
            cmd.extend(["--mod-out-dir", str(mod_out_dir)])
    if step_name in ("fallback", "package"):
        cmd.extend(["--output-dir", output_dir])
    if step_name == "fallback":
        # A fallback stub is the output of a source that FAILED to parse, so
        # it is placed by the same rule as a converted one.  Only `transpile`
        # used to be told the roots, so every stub landed at the output ROOT.
        for root in tree_roots or []:
            cmd.extend(["--tree-root", str(root)])
    if force:
        cmd.append("--force")
    return cmd


def cmd_status(work_dir: str, quiet: bool = False) -> None:
    """Show pipeline status."""
    if quiet:
        return
    completed = get_completed_steps(work_dir)
    next_step = get_next_step(work_dir)

    print(f"Work directory: {work_dir}")
    print(f"Completed steps: {completed if completed else '(none)'}")
    if next_step:
        print(f"Next step: {next_step}")
    else:
        print("All steps completed.")
    print()


def cmd_clean(work_dir: str, output_dir: str = ".f2c_output", quiet: bool = False) -> None:
    """Clean intermediate files."""
    import shutil
    wd = Path(work_dir)
    if wd.exists():
        shutil.rmtree(wd)
        if not quiet:
            print(f"Cleaned {work_dir}/")
    out = Path(output_dir)
    if out.exists() and out.resolve() != wd.resolve():
        shutil.rmtree(out)
        if not quiet:
            print(f"Cleaned {output_dir}/")


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the ALForce command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="ALForce — Fortran to C++17 Transpiler",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  alforce hello.f90 -o out              # Transpile a single file
  alforce src/ -o out --emit-cmake      # Transpile a project and emit CMakeLists.txt
  alforce --config project.json         # Use JSON config
  alforce --compile-commands cc.json    # Use compile_commands.json
  alforce --status                      # Show pipeline status
  alforce --clean                       # Clean intermediate and output files
        """
    )

    io_grp = parser.add_argument_group("Input & Output")
    io_grp.add_argument("paths", nargs="*", help="Input paths (files, dirs, globs, or JSON config)")
    io_grp.add_argument("--output-dir", "-o", default=".f2c_output",
                        help="Output directory for generated C++ (default: .f2c_output)")
    io_grp.add_argument("--work-dir", "-w", default=None,
                        help="Working directory for intermediates (default: <output-dir>/.f2c_work)")
    io_grp.add_argument("--config", "-c", default=None, help="JSON config file path")
    io_grp.add_argument("--project", default=None, help="Scan project directory recursively")
    io_grp.add_argument("--manifest", default=None, help="Manifest JSON file (with --project)")
    io_grp.add_argument("--single", default=None, help="Single file: treat file's parent dir as project root")
    io_grp.add_argument("--inplace", action="store_true",
                        help="Generate .cpp/.h next to original .f source files")
    io_grp.add_argument("--copy-runtime", action="store_true",
                        help="Copy runtime/*.h into <output-dir>/runtime instead of symlinking")
    io_grp.add_argument("--emit-cmake", action="store_true",
                        help="Generate <output-dir>/CMakeLists.txt alongside the emitted C++")

    dialect_grp = parser.add_argument_group("Fortran Dialect & ABI")
    dialect_grp.add_argument("--fc", default="gfortran", help="Fortran compiler name (gfortran, ifort, etc.)")
    dialect_grp.add_argument("--int8", action="store_true", help="Assume INTEGER is 8 bytes (Fortran -i8)")
    dialect_grp.add_argument("--real8", action="store_true", help="Assume REAL is 8 bytes (Fortran -r8)")
    dialect_grp.add_argument("--fno-automatic", action="store_true",
                             help="All local variables are implicitly SAVE'd (gfortran -fno-automatic / ifort -save)")
    dialect_grp.add_argument("--finit-local-zero", action="store_true",
                             help="Initialize local INTEGER/REAL/COMPLEX to zero (gfortran -finit-local-zero)")
    dialect_grp.add_argument("--include-dir", action="append", default=[],
                             help="Additional directory to search for INCLUDE files (may be repeated)")

    proj_grp = parser.add_argument_group("Multi-file & Large Projects")
    proj_grp.add_argument("--compile-commands", default=None,
                          help="compile_commands.json with per-file compiler flags")
    proj_grp.add_argument("--compile-commands-tree-root", default=None,
                          help="What ${TREE} means in --compile-commands (the tree the protocol was captured from)")
    proj_grp.add_argument("--compile-commands-corpus-root", default=None,
                          help="What ${CORPUS} means in --compile-commands (the corpus checkout the protocol sits beside)")
    proj_grp.add_argument("--tree-root", action="append", default=[],
                          help="Root of a source tree (repeatable); each file keeps its path below the root containing it")
    proj_grp.add_argument("--mod-dir", action="append", default=[],
                          help="Directory to search for .f2cmod files (repeatable); also receives emitted .f2cmod")
    proj_grp.add_argument("--mod-out-dir", default=None,
                          help="Explicit output directory for emitted .f2cmod files")
    proj_grp.add_argument("--batch-size", type=int, default=None,
                          help="Transpile in bounded-memory batches of N files via .f2cmod (0 disables; auto at >500 files)")
    proj_grp.add_argument("--batch-jobs", type=int, default=4,
                          help="Max concurrent batch subprocesses in batched .f2cmod mode (default: 4)")

    ctrl_grp = parser.add_argument_group("Pipeline Control")
    ctrl_grp.add_argument("--force", "-f", action="store_true", help="Force re-run all steps")
    ctrl_grp.add_argument("--dry-run", action="store_true", help="Show what would be done")
    ctrl_grp.add_argument("--status", action="store_true", help="Show pipeline status")
    ctrl_grp.add_argument("--clean", action="store_true", help="Clean intermediate files")
    ctrl_grp.add_argument("--quiet", "-q", action="store_true", help="Suppress all stdout output")
    ctrl_grp.add_argument("--version", "-V", action="version", version=f"alforce {__version__}")
    ctrl_grp.add_argument("--from-step", default=None, choices=[s[0] for s in STEPS],
                          help="Start from this step")
    ctrl_grp.add_argument("--to-step", default=None, choices=[s[0] for s in STEPS],
                          help="Stop after this step")
    ctrl_grp.add_argument("--step", default=None, choices=[s[0] for s in STEPS],
                          help="Run only this single step")

    dbg_grp = parser.add_argument_group("Internal / Debugging")
    dbg_grp.add_argument("--source-map", action="store_true",
                         help="Transpile: emit #line source-mapping directives in generated C++")
    dbg_grp.add_argument("--stop-after", default=None,
                         help="Transpile: run the pipeline up to and including this pass name, then stop")
    dbg_grp.add_argument("--pass-filter", default=None,
                         help="Transpile: only run passes whose name contains this substring")
    dbg_grp.add_argument("--bisect-limit", type=int, default=None,
                         help="Transpile: stop after this many executed passes (opt-bisect style)")
    dbg_grp.add_argument("--debug-pipeline", action="store_true",
                         help="Transpile: write a per-pass JSON snapshot (HIR/CppIR repr) into <output-dir>/pass_dumps/")
    dbg_grp.add_argument("--dump-ir", action="store_true",
                         help="Transpile: with --debug-pipeline, write the full HIR/CppIR tree JSON into each pass snapshot")
    return parser


def _load_json_config_paths(args: argparse.Namespace,
                            paths: List[str]) -> Tuple[List[str], Dict[str, Any]]:
    """Resolve paths and config from a JSON config/manifest path argument.

    Returns ``(paths, config)``.
    """
    config_path = args.paths[0]
    config = load_config(config_path)
    if is_manifest(config):
        config_dir = os.path.dirname(os.path.abspath(config_path))
        paths = [os.path.join(config_dir, p)
                 for p in config.get("f", []) + config.get("f90", [])]
    elif "f" in config:
        paths = config["f"]
    else:
        paths = [config_path]
    return paths, config

def _resolve_input_paths(args: argparse.Namespace
                         ) -> Tuple[List[str], Dict[str, Any]]:
    """Resolve input paths and config from CLI args (project/manifest/single/config).

    Returns ``(paths, config)``.
    """
    # Determine paths
    paths = list(args.paths) if args.paths else []

    # Project mode: scan directory or use existing manifest
    if args.project:
        if args.manifest:
            paths = load_manifest(args.manifest, root=args.project)
        else:
            manifest = scan_project(args.project)
            paths = [os.path.join(args.project, p)
                     for p in manifest.get("f", []) + manifest.get("f90", [])]
        if not paths:
            raise ConfigError("No Fortran files found in project")

    if args.manifest and not args.project:
        # Standalone manifest (paths relative to manifest's parent dir)
        paths = load_manifest(args.manifest)

    # Single file mode: treat file's parent directory as project root
    if args.single and not paths:
        single_path = args.single
        if not os.path.isfile(single_path):
            raise ConfigError(f"Single file not found: {single_path}")
        paths = [os.path.abspath(single_path)]

    if getattr(args, 'compile_commands', None) and not paths:
        from alforce.compile_commands import parse_compile_commands
        paths = [str(c.file) for c in parse_compile_commands(
            Path(args.compile_commands),
            tree_root=args.compile_commands_tree_root,
            corpus_root=args.compile_commands_corpus_root)]

    # Load config if specified (only if no paths from project/manifest)
    config = {}
    if args.config and not paths:
        config = load_config(args.config)
        if is_manifest(config):
            # Resolve relative paths against config file's parent dir
            config_dir = os.path.dirname(os.path.abspath(args.config))
            paths = [os.path.join(config_dir, p)
                     for p in config.get("f", []) + config.get("f90", [])]
        elif "f" in config:
            paths = config["f"]

    # Check for JSON config/manifest passed as path argument
    if not paths and len(args.paths) == 1 and args.paths[0].endswith(".json"):
        paths, config = _load_json_config_paths(args, paths)
    return paths, config

_FINGERPRINT_FILE = ".f2c_fingerprint.json"


def _sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _expand_input_files(paths: List[str]) -> List[Path]:
    """Expand file/dir/glob arguments into sorted unique Fortran source paths."""
    found: Dict[Path, None] = {}
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            found[p.resolve()] = None
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and child.suffix in FORTRAN_EXTS:
                    found[child.resolve()] = None
        else:
            for match in sorted(glob.glob(raw, recursive=True)):
                mp = Path(match)
                if mp.is_file() and mp.suffix in FORTRAN_EXTS:
                    found[mp.resolve()] = None
    return sorted(found.keys())


def _compute_input_fingerprint(args: argparse.Namespace, paths: List[str]) -> str:
    """Compute a deterministic JSON fingerprint of all inputs and flags."""
    files_fp = [[str(p), _sha256_file(p)] for p in _expand_input_files(paths)]
    extra_hashes: Dict[str, Optional[str]] = {}
    for attr in ("compile_commands", "config"):
        val = getattr(args, attr, None)
        if val and os.path.isfile(val):
            extra_hashes[attr] = _sha256_file(Path(val))
        else:
            extra_hashes[attr] = None

    payload = {
        "version": __version__,
        "files": files_fp,
        "extra_hashes": extra_hashes,
        "flags": {
            "fc": args.fc,
            "int8": bool(args.int8),
            "real8": bool(args.real8),
            "fno_automatic": bool(args.fno_automatic),
            "finit_local_zero": bool(args.finit_local_zero),
            "inplace": bool(args.inplace),
            "include_dir": list(args.include_dir or []),
            "compile_commands": getattr(args, "compile_commands", None),
            "compile_commands_tree_root": getattr(args, "compile_commands_tree_root", None),
            "compile_commands_corpus_root": getattr(args, "compile_commands_corpus_root", None),
            "tree_root": list(getattr(args, "tree_root", None) or []),
            "mod_dir": list(getattr(args, "mod_dir", None) or []),
            "mod_out_dir": getattr(args, "mod_out_dir", None),
            "source_map": bool(args.source_map),
            "stop_after": getattr(args, "stop_after", None),
            "pass_filter": getattr(args, "pass_filter", None),
            "bisect_limit": getattr(args, "bisect_limit", None),
            "copy_runtime": bool(getattr(args, "copy_runtime", False)),
        },
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _cached_outputs_present(work_dir: str, output_dir: str, inplace: bool) -> bool:
    """True when cached outputs on disk match generate.json expectations."""
    if not inplace and not (Path(output_dir) / "runtime" / "common.h").is_file():
        return False
    gen_path = Path(work_dir) / "generate.json"
    if not gen_path.is_file():
        return True
    try:
        gen_data = read_json(work_dir, "generate.json")
    except Exception:
        return False
    out_root = Path(output_dir)
    if not inplace:
        existing_names = {
            p.name for p in out_root.rglob("*.cpp")
            if ".f2c_work" not in p.parts and "runtime" not in p.parts
        }
        for entry in gen_data.get("files", []):
            fname = entry.get("file", "")
            if fname and fname not in existing_names:
                return False
        if gen_data.get("common_blocks") and not (out_root / "common_blocks.cpp").is_file():
            return False
    return True


def _run_pipeline_steps(args: argparse.Namespace, paths: List[str],
                        start_idx: int, end_idx: int) -> None:
    """Run the pipeline steps from *start_idx* through *end_idx*."""
    will_parse_in_process = any(STEPS[j][0] == "parse" for j in range(start_idx, end_idx + 1))
    copy_runtime = bool(getattr(args, "copy_runtime", False))
    emit_cmake = bool(getattr(args, "emit_cmake", False))

    fp_path = Path(args.work_dir) / _FINGERPRINT_FILE
    track_fingerprint = (start_idx == 0 and not args.step and not args.from_step)
    current_fp: Optional[str] = None
    effective_force = bool(args.force)

    if track_fingerprint:
        current_fp = _compute_input_fingerprint(args, paths)
        old_fp = fp_path.read_text(encoding="utf-8") if fp_path.is_file() else None
        if (
            effective_force
            or old_fp != current_fp
            or not _cached_outputs_present(args.work_dir, args.output_dir, args.inplace)
        ):
            effective_force = True
            if fp_path.is_file():
                fp_path.unlink()

    try:
        for i in range(start_idx, end_idx + 1):
            step_name, script = STEPS[i]

            # Check if step is already done (skip for incremental)
            if check_step_done(step_name, args.work_dir) and not effective_force and not args.step:
                if not args.quiet:
                    print(f"[SKIP] {step_name} \u2014 inputs unchanged (use --force to re-run)")
                continue

            run_step(step_name, script, args.work_dir,
                    paths=paths if step_name == "discover" else None,
                    config_path=args.config,
                    output_dir=args.output_dir,
                    force=effective_force,
                    int8=args.int8,
                    real8=args.real8,
                    fno_automatic=args.fno_automatic,
                    finit_local_zero=args.finit_local_zero,
                    fc=args.fc,
                    include_dirs=args.include_dir,
                    compile_commands=args.compile_commands,
                    tree_roots=args.tree_root,
                    compile_commands_tree_root=args.compile_commands_tree_root,
                    compile_commands_corpus_root=args.compile_commands_corpus_root,
                    abi=getattr(args, "abi", None) if step_name == "discover" else None,
                    quiet=args.quiet,
                    inplace=args.inplace,
                    stop_after=args.stop_after,
                    pass_filter=args.pass_filter,
                    bisect_limit=args.bisect_limit,
                    debug_pipeline=args.debug_pipeline,
                    source_map=args.source_map,
                    dump_ir=args.dump_ir,
                    defer_preproc_models=will_parse_in_process,
                    mod_dirs=getattr(args, "mod_dir", None) or None,
                    mod_out_dir=(
                        getattr(args, "mod_out_dir", None)
                        or ((getattr(args, "mod_dir", None) or [None])[0])
                    ),
                    copy_runtime=copy_runtime)
    finally:
        clear_live_handoffs(args.work_dir)
        _IN_PROCESS_RESULTS.pop((args.work_dir, "preproc"), None)
        _IN_PROCESS_RESULTS.pop((args.work_dir, "parse"), None)
        _IN_PROCESS_MODELS.pop((args.work_dir, "preproc"), None)
        _IN_PROCESS_MODELS.pop((args.work_dir, "parse"), None)

    if track_fingerprint and current_fp is not None:
        fp_path.write_text(current_fp, encoding="utf-8")

    ran_transpile = any(
        STEPS[j][0] in ("transpile", "package")
        for j in range(start_idx, end_idx + 1)
    )
    if ran_transpile and not args.inplace:
        cpp_files = collect_emitted_cpp_files(args.output_dir)
        if cpp_files:
            info = analyze_generated_cpp(cpp_files)
            if emit_cmake:
                write_cmakelists(args.output_dir, cpp_files, args.fc, info)
            if not args.quiet:
                hint = format_compile_hint(
                    args.output_dir, cpp_files, args.fc, info,
                    emitted_cmake=emit_cmake,
                )
                if hint:
                    print()
                    print(hint)

    if not args.quiet:
        print()
        print("Pipeline complete.")

def _split_paths_by_abi_group_with_overlap(
    args: argparse.Namespace,
    paths: List[str],
    start_idx: int,
    end_idx: int,
) -> Tuple[List[tuple[tuple[int, int], List[str]]], bool]:
    """Split *paths* into ``(int_width, real_width)`` ABI sessions.

    Returns ``(groups, has_dual_abi_source)``, where ``has_dual_abi_source`` is
    ``True`` when at least one input source declares multiple distinct ABIs in
    ``compile_commands.json`` (so shard outputs must be isolated per ABI).
    """
    default_abi = (8 if args.int8 else 4, 8 if args.real8 else 4)
    if (
        not getattr(args, "compile_commands", None)
        or start_idx != 0
        or end_idx < STEP_INDEX["transpile"]
        or getattr(args, "step", None)
        or not paths
    ):
        return [(default_abi, paths)], False

    from pathlib import Path
    from alforce.compile_commands import parse_compile_commands

    entries = parse_compile_commands(
        Path(args.compile_commands),
        tree_root=args.compile_commands_tree_root,
        corpus_root=args.compile_commands_corpus_root,
    )
    abis_by_path: dict[str, list[tuple[int, int]]] = {}
    for c in entries:
        key = os.path.normpath(str(c.file))
        abi = (c.flags.int_width, c.flags.real_width)
        bucket = abis_by_path.setdefault(key, [])
        if abi not in bucket:
            bucket.append(abi)
    groups: dict[tuple[int, int], List[str]] = {}
    has_dual_abi_source = False
    for p in paths:
        abis = abis_by_path.get(os.path.normpath(p), [default_abi])
        if len(abis) > 1:
            has_dual_abi_source = True
        for abi in abis:
            group = groups.setdefault(abi, [])
            if p not in group:
                group.append(p)
    if len(groups) <= 1:
        return [(default_abi, paths)], False

    import re
    from alforce.hir.source_normalization import (
        _is_fixed_format,
        _join_fixed_format,
        _strip_inline_comment,
    )
    from alforce.lexer.lexer import FortranLexer

    mod_def_re = re.compile(
        r"^\s*(?:\d+\s+)?module\s+(?!procedure\b)([a-zA-Z_]\w*)\b",
        re.IGNORECASE,
    )
    use_re = re.compile(
        r"^\s*(?:\d+\s+)?use(?:\s*,\s*(?:non_)?intrinsic)?\s*(?:::\s*)?([a-zA-Z_]\w*)\b",
        re.IGNORECASE,
    )

    def _split_semicolons(stmt_line: str) -> list[str]:
        parts: list[str] = []
        buf: list[str] = []
        in_str = False
        quote = ""
        i = 0
        n = len(stmt_line)
        while i < n:
            ch = stmt_line[i]
            if in_str:
                buf.append(ch)
                if ch == quote:
                    if i + 1 < n and stmt_line[i + 1] == quote:
                        buf.append(stmt_line[i + 1])
                        i += 2
                        continue
                    in_str = False
            elif ch in ("'", '"'):
                in_str = True
                quote = ch
                buf.append(ch)
            elif ch == ";":
                part = "".join(buf).strip()
                if part:
                    parts.append(part)
                buf.clear()
            else:
                buf.append(ch)
            i += 1
        tail = "".join(buf).strip()
        if tail:
            parts.append(tail)
        return parts

    def _logical_statements(text: str, path_str: str) -> list[str]:
        raw_lines = text.splitlines()
        if _is_fixed_format(path_str, text):
            logical = _join_fixed_format(raw_lines)
        else:
            lexer = FortranLexer("", free_format=True)
            logical = []
            buf = ""
            for raw_line in raw_lines:
                stripped = raw_line.strip()
                if not stripped or (stripped.startswith("!") and not stripped.lower().startswith("!$omp")):
                    continue
                if stripped.startswith("#"):
                    if buf:
                        logical.append(buf)
                        buf = ""
                    continue
                in_str, quote = lexer._string_state_at_end(buf)
                cleaned = lexer._remove_inline_comments(stripped, in_str, quote)
                trailing = cleaned.endswith("&")
                if stripped.startswith("&"):
                    cleaned = cleaned[1:]
                if trailing:
                    buf += cleaned[:-1]
                else:
                    buf += cleaned
                    logical.append(buf)
                    buf = ""
            if buf:
                logical.append(buf)
        stmts: list[str] = []
        for ln in logical:
            clean = _strip_inline_comment(ln).strip()
            if not clean:
                continue
            stmts.extend(_split_semicolons(clean))
        return stmts

    mod_to_file: dict[str, str] = {}
    file_defs: dict[str, set[str]] = {}
    file_uses: dict[str, set[str]] = {}
    for p in paths:
        try:
            text = Path(p).read_text(encoding="utf-8", errors="replace")
        except OSError:
            file_defs[p] = set()
            file_uses[p] = set()
            continue
        defs: set[str] = set()
        uses: set[str] = set()
        for stmt in _logical_statements(text, p):
            m_def = mod_def_re.match(stmt)
            if m_def:
                defs.add(m_def.group(1).lower())
                continue
            m_use = use_re.match(stmt)
            if m_use:
                uses.add(m_use.group(1).lower())
        file_defs[p] = defs
        file_uses[p] = uses
        for m in defs:
            mod_to_file.setdefault(m, p)

    for group_paths in groups.values():
        present_files = set(group_paths)
        local_mods: set[str] = set()
        for gp in group_paths:
            local_mods.update(file_defs.get(gp, ()))
        worklist = list(group_paths)
        while worklist:
            cur = worklist.pop()
            for mod in file_uses.get(cur, ()):
                if mod in local_mods:
                    continue
                prov = mod_to_file.get(mod)
                if prov is not None and prov not in present_files:
                    present_files.add(prov)
                    group_paths.append(prov)
                    local_mods.update(file_defs.get(prov, ()))
                    worklist.append(prov)

    return list(groups.items()), has_dual_abi_source


def _split_paths_by_abi_group(
    args: argparse.Namespace,
    paths: List[str],
    start_idx: int,
    end_idx: int,
) -> List[tuple[tuple[int, int], List[str]]]:
    """Split *paths* into independent ``(int_width, real_width)`` ABI sessions."""
    groups, _ = _split_paths_by_abi_group_with_overlap(args, paths, start_idx, end_idx)
    return groups


def _effective_batch_size(
    args: argparse.Namespace,
    n_files: int,
    start_idx: int,
    end_idx: int,
) -> Optional[int]:
    """Return active Stage A/B batch size, or ``None`` for single-shot execution."""
    if (
        start_idx != 0
        or end_idx < STEP_INDEX["transpile"]
        or getattr(args, "step", None)
        or n_files <= 1
    ):
        return None
    bs = getattr(args, "batch_size", None)
    if bs is not None:
        return bs if bs > 0 else None
    return 256 if n_files > 500 else None


def _batched_transpile_worker(
    shard_args: argparse.Namespace,
    batch_entries: List[Dict[str, Any]],
    batch_work: str,
    f2cmod_dir: str,
    emit_f2cmod: bool,
    session_has_program: bool,
    cb_out_path: str,
) -> None:
    """Preprocess, parse, and transpile one bounded batch in a single pass."""
    import json
    import shutil

    from alforce.pipeline_utils import read_json, write_json

    os.makedirs(batch_work, exist_ok=True)
    write_json(batch_work, "manifest.json", {"files": batch_entries, "count": len(batch_entries)})
    try:
        run_step(
            "survey",
            _STEP_SCRIPTS["survey"],
            batch_work,
            config_path=shard_args.config,
            force=True,
            quiet=shard_args.quiet,
        )
        run_step(
            "preproc",
            _STEP_SCRIPTS["preproc"],
            batch_work,
            include_dirs=shard_args.include_dir,
            fc=shard_args.fc,
            force=True,
            quiet=shard_args.quiet,
            defer_preproc_models=True,
        )
        run_step(
            "parse",
            _STEP_SCRIPTS["parse"],
            batch_work,
            force=True,
            quiet=shard_args.quiet,
        )
        run_step(
            "fallback",
            _STEP_SCRIPTS["fallback"],
            batch_work,
            output_dir=shard_args.output_dir,
            tree_roots=shard_args.tree_root,
            force=True,
            quiet=shard_args.quiet,
        )
        run_step(
            "transpile",
            _STEP_SCRIPTS["transpile"],
            batch_work,
            output_dir=shard_args.output_dir,
            force=True,
            int8=shard_args.int8,
            real8=shard_args.real8,
            fno_automatic=shard_args.fno_automatic,
            finit_local_zero=shard_args.finit_local_zero,
            fc=shard_args.fc,
            tree_roots=shard_args.tree_root,
            quiet=shard_args.quiet,
            inplace=shard_args.inplace,
            stop_after=shard_args.stop_after,
            pass_filter=shard_args.pass_filter,
            bisect_limit=shard_args.bisect_limit,
            debug_pipeline=shard_args.debug_pipeline,
            source_map=shard_args.source_map,
            dump_ir=shard_args.dump_ir,
            mod_dirs=[f2cmod_dir],
            mod_out_dir=f2cmod_dir if emit_f2cmod else None,
            preloaded_f2cmod_paths=None,
            session_has_program_override=session_has_program,
            write_shared_headers=False,
        )
        parse_data = read_json(batch_work, "parse.json")
        gen = read_json(batch_work, "generate.json")
        summary = {
            "common_blocks": gen.get("common_blocks", []),
            "parse_files": [
                {
                    "id": f.get("id", ""),
                    "status": f.get("status", ""),
                    "source_path": f.get("source_path", ""),
                }
                for f in parse_data.get("files", [])
            ],
            "gen_files": [
                {
                    "file": f.get("file", ""),
                    "header": f.get("header", ""),
                }
                for f in gen.get("files", [])
            ],
        }
        with open(cb_out_path, "w", encoding="utf-8") as fh:
            json.dump(summary, fh)
    finally:
        clear_live_handoffs(batch_work)
        _IN_PROCESS_RESULTS.pop((batch_work, "preproc"), None)
        _IN_PROCESS_RESULTS.pop((batch_work, "parse"), None)
        _IN_PROCESS_MODELS.pop((batch_work, "preproc"), None)
        _IN_PROCESS_MODELS.pop((batch_work, "parse"), None)
        shutil.rmtree(batch_work, ignore_errors=True)


def _default_entry_weight(item: Any) -> int:
    """Estimate transpile cost from source file size in bytes (1 if unavailable)."""
    if isinstance(item, dict):
        sp = item.get("path")
        if sp:
            try:
                return max(1, os.path.getsize(str(sp)))
            except OSError:
                return 1
    return 1


def _item_sort_key(item: Any, fallback_idx: int) -> str:
    if isinstance(item, dict) and "path" in item:
        return str(item["path"])
    return str(fallback_idx)


def _split_balanced(
    items: List[Any],
    bsize: int,
    jobs: int,
    *,
    weight_fn: Optional[Callable[[Any], int]] = None,
) -> List[List[Any]]:
    """Partition ``items`` into balanced batches using deterministic LPT bin-packing."""
    if not items:
        return []
    bsize = max(1, bsize)
    jobs = max(1, jobs)
    if len(items) <= bsize:
        return [list(items)]
    n_batches = (len(items) + bsize - 1) // bsize
    if n_batches < jobs:
        n_batches = min(jobs, max(n_batches, len(items) // 64))
    if n_batches <= 1:
        return [list(items)]

    wfn = weight_fn or _default_entry_weight
    scored = [
        (max(1, int(wfn(it))), _item_sort_key(it, idx), idx, it)
        for idx, it in enumerate(items)
    ]
    # Longest Processing Time first; tie-break deterministically by key then index.
    scored.sort(key=lambda row: (-row[0], row[1], row[2]))

    bins: List[List[Any]] = [[] for _ in range(n_batches)]
    bin_weights: List[int] = [0] * n_batches

    for w, _k, _idx, it in scored:
        best_bin = min(
            (bi for bi in range(n_batches) if len(bins[bi]) < bsize),
            key=lambda bi: (bin_weights[bi], len(bins[bi]), bi),
        )
        bins[best_bin].append(it)
        bin_weights[best_bin] += w

    return [b for b in bins if b]


def _run_batched_pipeline(
    args: argparse.Namespace,
    paths: List[str],
    batch_size: int,
) -> None:
    """Two-stage bounded-memory transpilation via persistent ``.f2cmod`` artifacts."""
    import copy
    import json
    import multiprocessing
    import re

    from alforce.cpp_ir.emitter import CppEmitter
    from alforce.cpp_ir.nodes import CppCommonBlock
    from alforce.pipeline_utils import read_json, write_json
    from alforce.steps.step6_transpile import _bundle_runtime

    work_dir = args.work_dir
    f2cmod_dir = os.path.join(work_dir, ".f2cmod")
    os.makedirs(f2cmod_dir, exist_ok=True)

    shard_args = copy.copy(args)
    if not shard_args.inplace:
        _bundle_runtime(shard_args.output_dir)
    max_jobs = max(1, int(getattr(shard_args, "batch_jobs", 4) or 4))
    if not shard_args.tree_root and len(paths) > 1:
        parents = [str(Path(p).resolve().parent) for p in paths]
        common_root = os.path.commonpath(parents)
        if common_root and common_root != "/":
            shard_args.tree_root = [common_root]

    # Step 0: discover once for the shard
    run_step(
        "discover",
        _STEP_SCRIPTS["discover"],
        work_dir,
        paths=paths,
        config_path=shard_args.config,
        compile_commands=shard_args.compile_commands,
        compile_commands_tree_root=shard_args.compile_commands_tree_root,
        compile_commands_corpus_root=shard_args.compile_commands_corpus_root,
        abi=getattr(shard_args, "abi", None),
        force=True,
        quiet=shard_args.quiet,
    )
    manifest = read_json(work_dir, "manifest.json")
    all_entries: List[Dict[str, Any]] = list(manifest.get("files", []))
    mp_ctx = multiprocessing.get_context("spawn")

    # Pre-scan sources once to build topological MODULE/SUBMODULE levels and detect PROGRAM.
    mod_def_re = re.compile(
        r"^\s*module\s+(?!procedure\b)([a-zA-Z_]\w*)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    submod_def_re = re.compile(
        r"^\s*submodule\s*\(\s*([a-zA-Z_]\w*)(?:\s*:\s*([a-zA-Z_]\w*))?\s*\)\s*([a-zA-Z_]\w*)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    prog_def_re = re.compile(r"^\s*program\b", re.IGNORECASE | re.MULTILINE)
    use_stmt_re = re.compile(
        r"^\s*use(?:\s*,\s*(?:non_)?intrinsic)?\s*(?:::\s*)?([a-zA-Z_]\w*)\b",
        re.IGNORECASE | re.MULTILINE,
    )

    mod_to_idx: Dict[str, int] = {}
    entry_uses: Dict[int, set[str]] = {}
    module_indices: List[int] = []
    non_module_indices: List[int] = []
    session_has_program = False

    for idx_e, entry in enumerate(all_entries):
        sp = str(entry.get("path", ""))
        text = ""
        if sp:
            try:
                text = Path(sp).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
        if not session_has_program and text and prog_def_re.search(text):
            session_has_program = True
        defs = [m.lower() for m in mod_def_re.findall(text)]
        sub_matches = submod_def_re.findall(text)
        uses = {m.lower() for m in use_stmt_re.findall(text)}
        for anc, parent_sub, sub_name in sub_matches:
            uses.add(anc.lower())
            if parent_sub:
                uses.add(parent_sub.lower())
            defs.append(sub_name.lower())
        if defs:
            module_indices.append(idx_e)
            for d in defs:
                mod_to_idx.setdefault(d, idx_e)
            entry_uses[idx_e] = uses
        else:
            non_module_indices.append(idx_e)

    # Topological layering over MODULE/SUBMODULE providers (Kahn's level-by-level).
    remaining = set(module_indices)
    deps_of: Dict[int, set[int]] = {}
    rev_deps: Dict[int, list[int]] = {i: [] for i in module_indices}
    for i in module_indices:
        ds = {mod_to_idx[u] for u in entry_uses.get(i, ()) if u in mod_to_idx and mod_to_idx[u] != i}
        deps_of[i] = ds
        for d in ds:
            rev_deps[d].append(i)
    in_deg = {i: len(deps_of[i]) for i in module_indices}

    raw_mod_levels: List[List[int]] = []
    while remaining:
        ready = sorted(i for i in remaining if in_deg[i] == 0)
        if not ready:
            min_d = min(in_deg[i] for i in remaining)
            ready = sorted(i for i in remaining if in_deg[i] == min_d)
        raw_mod_levels.append(ready)
        for i in ready:
            remaining.remove(i)
            for dep_child in rev_deps.get(i, ()):
                if dep_child in remaining:
                    in_deg[dep_child] = max(0, in_deg[dep_child] - 1)

    levels: List[Tuple[bool, List[Dict[str, Any]]]] = []
    if raw_mod_levels:
        coalesced: List[List[int]] = [list(raw_mod_levels[0])]
        for nxt in raw_mod_levels[1:]:
            if len(coalesced[-1]) + len(nxt) <= batch_size:
                coalesced[-1].extend(nxt)
            else:
                coalesced.append(list(nxt))
        for grp in coalesced:
            levels.append((True, [all_entries[i] for i in grp]))

    if non_module_indices:
        levels.append((False, [all_entries[i] for i in non_module_indices]))

    def _run_pool(worker_fn: Callable[..., None], tasks: List[tuple[str, tuple[Any, ...]]]) -> None:
        active: List[tuple[str, Any]] = []
        idx_next = 0
        while idx_next < len(tasks) or active:
            while idx_next < len(tasks) and len(active) < max_jobs:
                label, w_args = tasks[idx_next]
                idx_next += 1
                proc = mp_ctx.Process(target=worker_fn, args=w_args)
                proc.start()
                active.append((label, proc))
            if not active:
                break
            finished_idx: Optional[int] = None
            for i_act, (_, p_act) in enumerate(active):
                if not p_act.is_alive():
                    finished_idx = i_act
                    break
            if finished_idx is None:
                active[0][1].join(timeout=0.1)
                continue
            label_done, p_done = active.pop(finished_idx)
            p_done.join()
            if p_done.exitcode != 0:
                for _, p_other in active:
                    p_other.terminate()
                raise PipelineError(
                    f"{label_done} failed with exit code {p_done.exitcode}",
                    code=p_done.exitcode or 1,
                )

    if not shard_args.quiet:
        mod_lvl_count = sum(1 for is_m, _ in levels if is_m)
        print(
            f"[F2CMOD] Topological single-pass: {len(module_indices)} module file(s) in "
            f"{mod_lvl_count} level(s), {len(non_module_indices)} non-module file(s), "
            f"batch_size<={batch_size}, jobs={max_jobs}",
            flush=True,
        )

    merged_cbs: Dict[str, Tuple[str, int]] = {}
    all_parse_files: List[Dict[str, Any]] = []
    all_gen_files: List[Dict[str, Any]] = []
    batch_counter = 0

    for lvl_idx, (emit_f2cmod, lvl_entries) in enumerate(levels):
        lvl_chunks = _split_balanced(lvl_entries, batch_size, max_jobs)
        lvl_tasks: List[tuple[str, tuple[Any, ...]]] = []
        cb_paths: List[str] = []
        if not shard_args.quiet:
            kind_lbl = "module" if emit_f2cmod else "consumer"
            print(
                f"  [LEVEL {lvl_idx + 1}/{len(levels)} ({kind_lbl})] "
                f"{len(lvl_entries)} file(s) in {len(lvl_chunks)} batch(es)",
                flush=True,
            )
        for chunk_entries in lvl_chunks:
            idx_b = batch_counter
            batch_counter += 1
            batch_work = os.path.join(work_dir, f"_batch_{idx_b}")
            cb_out = os.path.join(work_dir, f"_batch_cb_{idx_b}.json")
            cb_paths.append(cb_out)
            lvl_tasks.append((
                f"Batch {idx_b}",
                (
                    shard_args,
                    chunk_entries,
                    batch_work,
                    f2cmod_dir,
                    emit_f2cmod,
                    session_has_program,
                    cb_out,
                ),
            ))
        _run_pool(_batched_transpile_worker, lvl_tasks)

        for cb_out in cb_paths:
            if os.path.isfile(cb_out):
                with open(cb_out, encoding="utf-8") as fh:
                    summary = json.load(fh)
                for rec in summary.get("common_blocks", []):
                    cname = str(rec["cpp_name"])
                    bname = str(rec["name"])
                    sz = int(rec.get("size", 0) or 0)
                    prev = merged_cbs.get(cname)
                    if prev is None or sz > prev[1]:
                        merged_cbs[cname] = (bname, sz)
                all_parse_files.extend(summary.get("parse_files", []))
                all_gen_files.extend(summary.get("gen_files", []))
                try:
                    os.remove(cb_out)
                except OSError:
                    pass

    write_json(work_dir, "parse.json", {"files": all_parse_files})
    write_json(
        work_dir,
        "generate.json",
        {
            "files": all_gen_files,
            "common_blocks": [
                {"name": bname, "cpp_name": cname, "size": sz}
                for cname, (bname, sz) in sorted(merged_cbs.items())
            ],
        },
    )

    if merged_cbs and not shard_args.inplace:
        cb_objs = [
            CppCommonBlock(name=bname, cpp_name=cname, size=sz)
            for cname, (bname, sz) in sorted(merged_cbs.items())
        ]
        emitter = CppEmitter()
        os.makedirs(shard_args.output_dir, exist_ok=True)
        Path(shard_args.output_dir, "common_blocks.h").write_text(
            emitter.emit_common_blocks_header(cb_objs),
            encoding="utf-8",
            errors="surrogateescape",
        )
        Path(shard_args.output_dir, "common_blocks.cpp").write_text(
            emitter.emit_common_blocks_source(cb_objs),
            encoding="utf-8",
            errors="surrogateescape",
        )


def _run_abi_shard_entry(
    shard_args: argparse.Namespace,
    group_paths: List[str],
    start_idx: int,
    end_idx: int,
) -> None:
    """Run one ABI shard inside an isolated subprocess so OS exit reclaims all heap."""
    batch_size = _effective_batch_size(shard_args, len(group_paths), start_idx, end_idx)
    if batch_size is not None and len(group_paths) > batch_size:
        _run_batched_pipeline(shard_args, group_paths, batch_size)
    else:
        _run_pipeline_steps(shard_args, group_paths, start_idx, end_idx)


def main() -> None:
    parser = _build_arg_parser()
    args = parser.parse_args()

    # If work-dir not explicitly set, place it under output-dir
    if args.work_dir is None:
        args.work_dir = os.path.join(args.output_dir, ".f2c_work")

    # Handle meta-commands
    if args.clean:
        cmd_clean(args.work_dir, output_dir=args.output_dir, quiet=args.quiet)
        return

    if args.status:
        cmd_status(args.work_dir, quiet=args.quiet)
        return

    paths, config = _resolve_input_paths(args)

    if not paths and not args.from_step:
        raise ConfigError("No input paths specified. Usage: alforce <paths...>  or  alforce --from-step <step>")

    # Determine step range
    if args.step:
        # Single step
        start_idx = STEP_INDEX[args.step]
        end_idx = start_idx
    else:
        start_idx = STEP_INDEX.get(args.from_step, 0)
        end_idx = STEP_INDEX.get(args.to_step, len(STEPS) - 1)

    # Create work dir
    os.makedirs(args.work_dir, exist_ok=True)

    # Show plan
    if not args.quiet:
        print(f"ALForce Pipeline: steps {STEPS[start_idx][0]} \u2192 {STEPS[end_idx][0]}")
        print(f"Work dir: {args.work_dir}/")
        print(f"Output dir: {args.output_dir}/")
        if paths:
            print(f"Input: {len(paths)} path(s)")
        print()

    if args.dry_run:
        if not args.quiet:
            print("Dry run \u2014 no files will be modified.")
        return

    # Run steps (sharding by incompatible ABI width groups when present)
    abi_groups, has_dual_abi_source = _split_paths_by_abi_group_with_overlap(
        args, paths, start_idx, end_idx
    )
    if len(abi_groups) <= 1:
        batch_size = _effective_batch_size(args, len(paths), start_idx, end_idx)
        if batch_size is not None and len(paths) > batch_size:
            _run_batched_pipeline(args, paths, batch_size)
        else:
            _run_pipeline_steps(args, paths, start_idx, end_idx)
    else:
        import copy
        import multiprocessing

        mp_ctx = multiprocessing.get_context("spawn")
        for (iw, rw), group_paths in abi_groups:
            if not args.quiet:
                print(f"[ABI-SHARD] i{iw}_r{rw}: {len(group_paths)} file(s)", flush=True)
            shard_args = copy.copy(args)
            shard_args.work_dir = os.path.join(args.work_dir, f"_abi_i{iw}_r{rw}")
            if has_dual_abi_source and not args.inplace:
                shard_args.output_dir = os.path.join(args.output_dir, f"_abi_i{iw}_r{rw}")
                os.makedirs(shard_args.output_dir, exist_ok=True)
            shard_args.int8 = iw == 8
            shard_args.real8 = rw == 8
            shard_args.abi = (iw, rw)
            os.makedirs(shard_args.work_dir, exist_ok=True)
            proc = mp_ctx.Process(
                target=_run_abi_shard_entry,
                args=(shard_args, group_paths, start_idx, end_idx),
            )
            proc.start()
            proc.join()
            if proc.exitcode != 0:
                raise PipelineError(
                    f"ABI shard i{iw}_r{rw} failed with exit code {proc.exitcode}",
                    code=proc.exitcode or 1,
                )


def cli_main() -> int:
    """Run main() and translate PipelineError / SystemExit into an exit code."""
    try:
        main()
        return 0
    except PipelineError as e:
        print(f"[ERROR] {e.message}", file=sys.stderr)
        return e.code
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        if exc.code is not None:
            print(exc.code, file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    sys.exit(cli_main())
