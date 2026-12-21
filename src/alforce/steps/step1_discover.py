#!/usr/bin/env python3
"""
Step 1: DISCOVER — File discovery and manifest generation.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import os
from pathlib import Path
from typing import Any, Dict, Union

import argparse
from alforce.pipeline_utils import (
    write_json, setup_logging,
    collect_fortran_files, is_free_format, file_sha256,
    ConfigError,
)
from alforce.compile_commands import FileCompileFlags, compile_command_maps


def run_discover(
    work_dir: str,
    paths: list | None = None,
    config_path: str | None = None,
    compile_commands: str | None = None,
    compile_commands_tree_root: str | None = None,
    compile_commands_corpus_root: str | None = None,
    abi: tuple[int, int] | None = None,
    force: bool = False,
) -> dict:
    """Discover Fortran files and write manifest.json."""
    setup_logging(work_dir, "step1_discover")
    ns = argparse.Namespace(
        work_dir=work_dir,
        paths=list(paths or []),
        config=config_path,
        compile_commands=compile_commands,
        compile_commands_tree_root=compile_commands_tree_root,
        compile_commands_corpus_root=compile_commands_corpus_root,
        abi=abi,
        force=force,
    )
    config = _load_config(ns)
    resolved_paths = _resolve_input_paths(ns, config)
    if not resolved_paths:
        raise ConfigError("No input paths specified")
    files = collect_fortran_files(resolved_paths)
    manifest = _build_manifest(resolved_paths, ns, files)
    write_json(work_dir, "manifest.json", manifest)
    print(f"Discovered {len(files)} Fortran file(s)")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 1: Discover Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--paths", nargs="*", default=[], help="Input paths")
    parser.add_argument("--config", default=None, help="JSON config file path")
    parser.add_argument("--compile-commands", default=None,
                        help="compile_commands.json with per-file compiler flags")
    parser.add_argument("--compile-commands-tree-root", default=None,
                        help="What ${TREE} means in --compile-commands. The "
                             "protocol spells captured paths with it and "
                             "cannot carry its value without pinning itself "
                             "to one machine, so the caller says it")
    parser.add_argument("--compile-commands-corpus-root", default=None,
                        help="What ${CORPUS} means in --compile-commands")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    run_discover(
        args.work_dir,
        paths=args.paths,
        config_path=args.config,
        compile_commands=args.compile_commands,
        compile_commands_tree_root=args.compile_commands_tree_root,
        compile_commands_corpus_root=args.compile_commands_corpus_root,
        force=args.force,
    )


def _load_config(args: argparse.Namespace) -> dict:
    """Load the optional JSON config file."""
    if not args.config:
        return {}
    with open(args.config, "r") as f:
        import json
        return json.load(f)


def _resolve_input_paths(args: argparse.Namespace, config: dict) -> list:
    """Resolve input paths from CLI args or config."""
    paths = args.paths if args.paths else config.get("paths_input", [])
    if not paths and "f" in config:
        paths = config["f"]
    return paths


def _build_manifest(paths: list, args: argparse.Namespace,
                    files: list) -> Dict[str, Any]:
    """Build the discovery manifest dict with per-file metadata.

    The value type is stated because the body appends to ``manifest["files"]``
    and reads it back: without it mypy types that entry from its initializer
    (``[]``) and reports ``object`` — the immutable-ABC inference an
    un-annotated heterogeneous dict produces.
    """
    manifest: Dict[str, Any] = {
        "step": "discover",
        "version": "0.1.0",
        "config": {
            "paths_input": paths,
            "json_config_file": args.config,
        },
        "files": [],
        "total_count": len(files),
        "skipped": [],
    }
    # The compile database is invariant across the loop: parse it once.
    # Calling ``compile_command_map`` per file re-read and re-parsed the whole
    # file (and resolved every entry) once per source — O(files x db).  On
    # LAPACK's 6980-file tree against its 2.9 MB database that is ~4542 s of
    # discovery, which reads as a hang; corpora that never set
    # ``compile_commands`` never entered the branch and so never showed it.
    #
    # The two roots are the caller's answer to "what does the file's
    # ``${TREE}``/``${CORPUS}`` mean": a protocol keeps them as placeholders
    # so it stays replayable, and the reader must be told or it refuses
    # rather than resolving one as a relative path.
    cc_map: Dict[str, FileCompileFlags]
    macro_candidates: Dict[str, tuple[dict[str, object], ...]]
    if args.compile_commands:
        abi = getattr(args, "abi", None)
        if abi is not None:
            cc_map, macro_candidates = compile_command_maps(
                Path(args.compile_commands),
                tree_root=getattr(args, 'compile_commands_tree_root', None),
                corpus_root=getattr(args, 'compile_commands_corpus_root', None),
                abi=abi)
        else:
            cc_map, macro_candidates = compile_command_maps(
                Path(args.compile_commands),
                tree_root=getattr(args, 'compile_commands_tree_root', None),
                corpus_root=getattr(args, 'compile_commands_corpus_root', None))
    else:
        cc_map, macro_candidates = {}, {}
    for i, fpath in enumerate(files):
        # The map's values are FileCompileFlags objects, but an entry may be
        # missing ({} from the .get default) — and `.as_dict()` is what turns
        # either into the JSON-able mapping the manifest stores.  The empty
        # dict default is the "no compile command for this file" case.
        flags: Union[FileCompileFlags, Dict[str, Any]] = cc_map.get(
            os.path.abspath(fpath), {})
        flags_dict = flags.as_dict() if isinstance(flags, FileCompileFlags) \
            else flags
        fixed = flags_dict.get('fixed_format')
        fmt = "fixed" if fixed is True else (
            "free" if fixed is False else
            ("free" if is_free_format(fpath) else "fixed"))
        entry = {
            "id": f"f{i+1:03d}",
            "path": fpath,
            "abs_path": os.path.abspath(fpath),
            "format": fmt,
            "size_bytes": os.path.getsize(fpath),
            "sha256": file_sha256(fpath),
        }
        if flags_dict:
            entry["flags"] = flags_dict
        candidate_sets = macro_candidates.get(os.path.abspath(fpath), ())
        if candidate_sets:
            serialized_candidates: list[dict[str, object]] = []
            for candidate in candidate_sets:
                operations = candidate["operations"]
                if (not isinstance(operations, tuple)
                        or any(not isinstance(operation, str)
                               for operation in operations)):
                    raise ValueError("malformed compile-command macro candidate set")
                serialized_candidates.append({
                    **candidate, "operations": list(operations)})
            entry["external_macro_candidate_sets"] = serialized_candidates
        manifest["files"].append(entry)
    return manifest


if __name__ == "__main__":
    main()
