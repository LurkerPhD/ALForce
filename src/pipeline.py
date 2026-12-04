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
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from src.pipeline_utils import (
    check_step_done, get_completed_steps, get_next_step,
    load_config, scan_project, load_manifest,
    is_manifest, PipelineError, StepError, ConfigError,
    clear_live_handoffs,
)


STEPS = [
    ("discover",   "src.steps.step1_discover"),
    ("survey",     "src.steps.step_survey"),
    ("preproc",    "src.steps.step2_preproc"),
    ("parse",      "src.steps.step3_parse"),
    ("fallback",   "src.steps.step_fallback"),
    ("transpile",  "src.steps.step6_transpile"),
    ("package",    "src.steps.step7_package"),
]

STEP_INDEX = {name: i for i, (name, _) in enumerate(STEPS)}

# Determine the project root directory
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_STEP_SCRIPTS = {
    "discover":   os.path.join(_PROJECT_ROOT, "src", "steps", "step1_discover.py"),
    "survey":     os.path.join(_PROJECT_ROOT, "src", "steps", "step_survey.py"),
    "preproc":    os.path.join(_PROJECT_ROOT, "src", "steps", "step2_preproc.py"),
    "parse":      os.path.join(_PROJECT_ROOT, "src", "steps", "step3_parse.py"),
    "fallback":   os.path.join(_PROJECT_ROOT, "src", "steps", "step_fallback.py"),
    "transpile":  os.path.join(_PROJECT_ROOT, "src", "steps", "step6_transpile.py"),
    "package":    os.path.join(_PROJECT_ROOT, "src", "steps", "step7_package.py"),
}


# In-memory step runners (avoid subprocess serialization).  A step that runs
# in-process always names BOTH its module and its entry function; the
# annotation states that, so the lookup below cannot yield a half-filled pair.
_IN_PROCESS_STEPS: Dict[str, Tuple[str, str]] = {
    "discover":  ("src.steps.step1_discover", "run_discover"),
    "survey":    ("src.steps.step_survey", "run_survey"),
    "preproc":   ("src.steps.step2_preproc", "run_preproc"),
    "parse":     ("src.steps.step3_parse", "run_parse"),
    "fallback":  ("src.steps.step_fallback", "run_fallback"),
    "transpile": ("src.steps.step6_transpile", "run_transpile"),
    "package":   ("src.steps.step7_package", "run_package"),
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
             quiet: bool = False, inplace: bool = False,
             stop_after: Optional[str] = None,
             pass_filter: Optional[str] = None,
             bisect_limit: Optional[int] = None,
             debug_pipeline: bool = False,
             source_map: bool = False,
             dump_ir: bool = False,
             defer_preproc_models: bool = False) -> Optional[dict]:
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
            if defer_preproc_models and "defer_models" in getattr(
                    getattr(step_fn, "__code__", None), "co_varnames", ()):
                kwargs["defer_models"] = True
        elif step_name == "parse":
            pre_res = _IN_PROCESS_RESULTS.pop((work_dir, "preproc"), None)
            pre_models = _IN_PROCESS_MODELS.pop((work_dir, "preproc"), None)
            # External harnesses (e.g. build_impact_index) wrap run_parse with
            # a 3-argument lambda and rely on stash/pop via pipeline_utils.
            if "live_preproc_models" in getattr(
                    getattr(step_fn, "__code__", None), "co_varnames", ()):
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
                          compile_commands_corpus_root)

    if not quiet:
        print(f"[RUN ] {step_name} — {os.path.basename(cmd[1])}")
    stdout_val = subprocess.DEVNULL if quiet else None
    # Ensure subprocess inherits PYTHONPATH so `src.*` imports resolve
    env = os.environ.copy()
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{project_root}{os.pathsep}{existing}" if existing else project_root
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


def cmd_clean(work_dir: str, quiet: bool = False) -> None:
    """Clean intermediate files."""
    import shutil
    wd = Path(work_dir)
    if wd.exists():
        shutil.rmtree(wd)
        if not quiet:
            print(f"Cleaned {work_dir}/")
    out = Path(".f2c_output")
    if out.exists():
        shutil.rmtree(out)
        if not quiet:
            print("Cleaned .f2c_output/")


def _build_arg_parser() -> argparse.ArgumentParser:
    """Build the ALForce command-line argument parser."""
    parser = argparse.ArgumentParser(
        description="ALForce — Fortran to C++ Transpiler",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  alforce src/                          # Convert all Fortran files in src/
  alforce src/main.f                    # Convert a single file
  alforce --config project.json         # Use JSON config
  alforce --project /path/to/proj       # Scan project directory
  alforce --project /path --manifest m.json  # With manifest
  alforce --single path/to/a.f          # Single file (directory as project root)
  alforce --to-step parse src/          # Only parse, don't transpile
  alforce --from-step transpile         # Resume from transpilation
  alforce --step parse src/             # Run only the parse step
  alforce --status                      # Show pipeline status
  alforce --clean                       # Clean intermediate files
        """
    )

    parser.add_argument("paths", nargs="*", help="Input paths (files, dirs, globs, or JSON config)")
    parser.add_argument("--config", "-c", default=None, help="JSON config file path")
    parser.add_argument("--project", default=None, help="Scan project directory recursively")
    parser.add_argument("--manifest", default=None, help="Manifest JSON file (with --project)")
    parser.add_argument("--single", default=None, help="Single file: treat file's parent dir as project root")
    parser.add_argument("--work-dir", "-w", default=None, help="Working directory for intermediates (default: <output-dir>/.f2c_work)")
    parser.add_argument("--output-dir", "-o", default=".f2c_output", help="Output directory for generated C++")
    parser.add_argument("--from-step", default=None, choices=[s[0] for s in STEPS],
                       help="Start from this step")
    parser.add_argument("--to-step", default=None, choices=[s[0] for s in STEPS],
                       help="Stop after this step")
    parser.add_argument("--step", default=None, choices=[s[0] for s in STEPS],
                       help="Run only this single step")
    parser.add_argument("--force", "-f", action="store_true", help="Force re-run all steps")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be done")
    parser.add_argument("--status", action="store_true", help="Show pipeline status")
    parser.add_argument("--clean", action="store_true", help="Clean intermediate files")
    parser.add_argument("--int8", action="store_true", help="Assume INTEGER is 8 bytes (Fortran -i8)")
    parser.add_argument("--real8", action="store_true", help="Assume REAL is 8 bytes (Fortran -r8)")
    parser.add_argument("--fc", default="gfortran", help="Fortran compiler name (gfortran, ifort, etc.)")
    parser.add_argument("--fno-automatic", action="store_true",
                        help="All local variables are implicitly SAVE'd (gfortran -fno-automatic / ifort -save)")
    parser.add_argument("--finit-local-zero", action="store_true",
                        help="Initialize local INTEGER/REAL/COMPLEX to zero (gfortran -finit-local-zero); default off, matching gfortran")
    parser.add_argument("--inplace", action="store_true",
                        help="Generate .cpp/.h next to original .f source files")
    parser.add_argument("--include-dir", action="append", default=[],
                        help="Additional directory to search for INCLUDE files (may be repeated)")
    parser.add_argument("--compile-commands", default=None,
                        help="compile_commands.json with per-file compiler flags")
    parser.add_argument("--compile-commands-tree-root", default=None,
                        help="What ${TREE} means in --compile-commands (the "
                             "tree the protocol was captured from)")
    parser.add_argument("--compile-commands-corpus-root", default=None,
                        help="What ${CORPUS} means in --compile-commands (the "
                             "corpus checkout the protocol sits beside)")
    parser.add_argument("--tree-root", action="append", default=[],
                        help="Root of a source tree (repeatable); each file "
                             "keeps its path below the root containing it")
    parser.add_argument("--stop-after", default=None,
                        help="Transpile: run the pipeline up to and including this pass name, then stop")
    parser.add_argument("--pass-filter", default=None,
                        help="Transpile: only run passes whose name contains this substring")
    parser.add_argument("--bisect-limit", type=int, default=None,
                        help="Transpile: stop after this many executed passes (opt-bisect style)")
    parser.add_argument("--debug-pipeline", action="store_true",
                        help="Transpile: write a per-pass JSON snapshot (HIR/CppIR repr) into <output-dir>/pass_dumps/")
    parser.add_argument("--dump-ir", action="store_true",
                        help="Transpile: with --debug-pipeline, write the full "
                             "HIR/CppIR tree JSON into each pass snapshot "
                             "(diffable across builds)")
    parser.add_argument("--source-map", action="store_true",
                        help="Transpile: emit #line source-mapping directives in generated C++")
    parser.add_argument("--quiet", "-q", action="store_true",
                        help="Suppress all stdout output")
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
        from src.compile_commands import parse_compile_commands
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

def _run_pipeline_steps(args: argparse.Namespace, paths: List[str],
                        start_idx: int, end_idx: int) -> None:
    """Run the pipeline steps from *start_idx* through *end_idx*."""
    will_parse_in_process = any(STEPS[j][0] == "parse" for j in range(start_idx, end_idx + 1))
    try:
        for i in range(start_idx, end_idx + 1):
            step_name, script = STEPS[i]

            # Check if step is already done (skip for incremental)
            if check_step_done(step_name, args.work_dir) and not args.force and not args.step:
                if not args.quiet:
                    print(f"[SKIP] {step_name} \u2014 already done (use --force to re-run)")
                continue

            run_step(step_name, script, args.work_dir,
                    paths=paths if step_name == "discover" else None,
                    config_path=args.config,
                    output_dir=args.output_dir,
                    force=args.force,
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
                    quiet=args.quiet,
                    inplace=args.inplace,
                    stop_after=args.stop_after,
                    pass_filter=args.pass_filter,
                    bisect_limit=args.bisect_limit,
                    debug_pipeline=args.debug_pipeline,
                    source_map=args.source_map,
                    dump_ir=args.dump_ir,
                    defer_preproc_models=will_parse_in_process)
    finally:
        clear_live_handoffs(args.work_dir)
        _IN_PROCESS_RESULTS.pop((args.work_dir, "preproc"), None)
        _IN_PROCESS_RESULTS.pop((args.work_dir, "parse"), None)
        _IN_PROCESS_MODELS.pop((args.work_dir, "preproc"), None)
        _IN_PROCESS_MODELS.pop((args.work_dir, "parse"), None)

    if not args.quiet:
        print()
        print("Pipeline complete.")

def _split_paths_by_abi_group(
    args: argparse.Namespace,
    paths: List[str],
    start_idx: int,
    end_idx: int,
) -> List[tuple[tuple[int, int], List[str]]]:
    """Split *paths* into independent ``(int_width, real_width)`` ABI sessions."""
    default_abi = (8 if args.int8 else 4, 8 if args.real8 else 4)
    if (
        not getattr(args, "compile_commands", None)
        or start_idx != 0
        or end_idx < STEP_INDEX["transpile"]
        or getattr(args, "step", None)
        or len(paths) <= 1
    ):
        return [(default_abi, paths)]

    from pathlib import Path
    from src.compile_commands import parse_compile_commands

    entries = parse_compile_commands(
        Path(args.compile_commands),
        tree_root=args.compile_commands_tree_root,
        corpus_root=args.compile_commands_corpus_root,
    )
    by_path = {
        os.path.normpath(str(c.file)): (c.flags.int_width, c.flags.real_width)
        for c in entries
    }
    groups: dict[tuple[int, int], List[str]] = {}
    for p in paths:
        abi = by_path.get(os.path.normpath(p), default_abi)
        groups.setdefault(abi, []).append(p)
    if len(groups) <= 1:
        return [(default_abi, paths)]

    import re

    mod_def_re = re.compile(
        r"^\s*module\s+(?!procedure\b)([a-zA-Z_]\w*)\b",
        re.IGNORECASE | re.MULTILINE,
    )
    use_re = re.compile(
        r"^\s*use(?:\s*,\s*(?:non_)?intrinsic)?\s*(?:::\s*)?([a-zA-Z_]\w*)\b",
        re.IGNORECASE | re.MULTILINE,
    )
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
        defs = {m.lower() for m in mod_def_re.findall(text)}
        uses = {m.lower() for m in use_re.findall(text)}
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

    return list(groups.items())


def _run_abi_shard_entry(
    shard_args: argparse.Namespace,
    group_paths: List[str],
    start_idx: int,
    end_idx: int,
) -> None:
    """Run one ABI shard inside an isolated subprocess so OS exit reclaims all heap."""
    _run_pipeline_steps(shard_args, group_paths, start_idx, end_idx)


def main() -> None:
    parser = _build_arg_parser()
    args = parser.parse_args()

    # Handle meta-commands
    if args.clean:
        cmd_clean(args.work_dir, quiet=args.quiet)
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

    # If work-dir not explicitly set, place it under output-dir
    if args.work_dir is None:
        args.work_dir = os.path.join(args.output_dir, ".f2c_work")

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
    abi_groups = _split_paths_by_abi_group(args, paths, start_idx, end_idx)
    if len(abi_groups) <= 1:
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


if __name__ == "__main__":
    try:
        main()
    except PipelineError as e:
        print(f"[ERROR] {e.message}", file=sys.stderr)
        sys.exit(e.code)
