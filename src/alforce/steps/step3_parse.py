#!/usr/bin/env python3
"""
Step 3: PARSE — Fortran lexical analysis and parsing.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import os

import argparse
from dataclasses import dataclass, fields, is_dataclass
from typing import Any
from alforce.pipeline_utils import (
    PipelineError, read_json, write_json, setup_logging,
    pop_live_preproc, stash_live_parse,
)
from alforce.lexer.lexer import FortranLexer
from alforce.parser.parser import FortranParser, ParseError
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.source_event_builder import (
    source_event_bundle_from_data,
    source_token_dag_from_data,
)
from alforce.parser.guarded import GuardedSyntaxChoice, parse_token_dag
from alforce.hir.source_program_builder import (
    build_source_program, source_program_to_data,
)


def ast_to_dict(node: Any) -> Any:
    """Convert an AST node to a JSON-serializable dict.

    The SHAPE is ``ast_nodes.ast_node_to_dict``'s (stated once, beside the
    classes it describes); this is the entry the parse step publishes under.
    """
    from alforce.ast_nodes import ast_node_to_dict
    return ast_node_to_dict(node)


def _collect_unit_manifest_deps(node: Any, out: list[dict[str, Any]], seen: set[int]) -> None:
    """Collect minimal UseStmt/InterfaceBlock summaries required by parse.json readers."""
    if node is None or isinstance(node, (str, int, float, bool, bytes)):
        return
    nid = id(node)
    if nid in seen:
        return
    seen.add(nid)
    if isinstance(node, (list, tuple)):
        for child in node:
            _collect_unit_manifest_deps(child, out, seen)
        return
    if isinstance(node, dict):
        tt = node.get("__type__")
        if tt == "UseStmt":
            mod = node.get("module_name") or ""
            if mod:
                out.append({"__type__": "UseStmt", "module_name": str(mod)})
            return
        if tt == "InterfaceBlock":
            uses = sorted(str(u) for u in (node.get("uses") or ()) if u)
            if uses:
                out.append({"__type__": "InterfaceBlock", "uses": uses})
        for child in node.values():
            _collect_unit_manifest_deps(child, out, seen)
        return
    tname = type(node).__name__
    if tname == "UseStmt":
        mod = getattr(node, "module_name", "") or ""
        if mod:
            out.append({"__type__": "UseStmt", "module_name": str(mod)})
        return
    if tname == "InterfaceBlock":
        uses = sorted(str(u) for u in (getattr(node, "uses", ()) or ()) if u)
        if uses:
            out.append({"__type__": "InterfaceBlock", "uses": uses})
    if isinstance(node, GuardedSyntaxChoice):
        for arm in node.alternatives:
            _collect_unit_manifest_deps(arm.items, out, seen)
        return
    for attr in ("body", "contains", "then_body", "else_body", "else_if_blocks",
                 "cases", "default_body", "elsewhere", "branches", "arm_items", "items"):
        child = getattr(node, attr, None)
        if child is not None:
            _collect_unit_manifest_deps(child, out, seen)


def _summarize_unit_for_parse_json(item: Any) -> dict[str, Any]:
    """Build lightweight unit summary for parse.json without projecting full legacy AST."""
    deps: list[dict[str, Any]] = []
    _collect_unit_manifest_deps(item, deps, set())
    return {
        "__type__": type(item).__name__,
        "name": str(getattr(item, "name", "") or ""),
        "body": deps,
    }


def parse_file(file_text: str, source_file: str, free_format: bool) -> dict:
    """Parse a single Fortran file and return AST as dict."""
    # Tokenize
    lexer = FortranLexer(file_text, source_file, free_format)
    tokens = lexer.tokenize()

    # Create diagnostics collector for this file
    from alforce.diagnostics import DiagnosticCollector
    dc = DiagnosticCollector()

    # Parse
    parser = FortranParser(tokens, source_file, diagnostics=dc)
    try:
        units = parser.parse()
        errors = parser.errors if hasattr(parser, 'errors') else []
    except ParseError as e:
        # A single unparseable file must not abort the whole batch.  Treat
        # it as a per-file parse failure so run_parse prints ``[FAIL]`` and
        # ``parse_pipeline_failures`` can mark the stem F2C_FAIL.
        units = []
        errors = [str(e)]

    # Collect parser diagnostics
    parse_diags = dc.to_json()

    # Convert to dict
    units_dict = [ast_to_dict(u) for u in units]

    result_errors = [str(e) for e in errors]
    result_status = "error" if not units_dict and errors else "ok"

    return {
        "units": units_dict,
        "errors": result_errors,
        "diagnostics": parse_diags,
        "warnings": [],
        "status": result_status,
    }


def _parse_file_worker(finfo: dict) -> dict:
    """Parse a single preprocessed file (runs in a worker process).

    Standalone module-level function so it is picklable by the process pool.
    Returns the same per-file result dict run_parse assembles.
    """
    return _parse_file_worker_live(finfo)


def _parse_file_worker_live(
    finfo: dict,
    live_bundle_dag: tuple[Any, Any] | None = None,
    live_source_programs_out: dict[str, Any] | None = None,
    *,
    include_checkpoint: bool = True,
) -> dict:
    source_path = finfo["source_path"]
    dag_data = finfo.get("source_token_dag")
    bundle_data = finfo.get("source_event_bundle")
    if live_bundle_dag is not None:
        bundle, dag = live_bundle_dag
    elif isinstance(dag_data, dict):
        dag = source_token_dag_from_data(dag_data)
        # The DAG checkpoint owns the identical SourceEventBundle provenance owner.
        bundle = (source_event_bundle_from_data(bundle_data)
                  if isinstance(bundle_data, dict) else dag.source_bundle)
    elif not include_checkpoint:
        raise PipelineError(
            "In-memory preproc models are not available; on-disk source "
            "checkpoints are disabled — run from preproc or earlier",
            step="parse",
        )
    else:
        return {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": ["preprocess result is missing the authoritative SourceTokenDAG"],
        }
    inline_dag = dag_data if include_checkpoint else None
    if dag.diagnostics:
        dag_arena = GuardArena.from_snapshot(dag.guard_domain)
        fatal_diags = [
            diagnostic
            for diagnostic in dag.diagnostics
            if not (
                diagnostic.code == "SOURCE_MACRO_CANDIDATE_INPUT_MISSING"
                and diagnostic.guard != dag_arena.true()
                and dag_arena.satisfiable(dag_arena.not_(diagnostic.guard)) is Proof.YES
            )
        ]
        if fatal_diags:
            diagnostics = [
                f"{diagnostic.code}: {diagnostic.message}"
                for diagnostic in fatal_diags
            ]
            failed: dict[str, Any] = {
                "id": finfo["id"],
                "source_path": source_path,
                "status": "error",
                "errors": diagnostics,
            }
            if inline_dag is not None:
                failed["source_token_dag"] = inline_dag
            return failed

    fmt = finfo.get("format", "")
    if fmt == "fixed":
        is_free = False
    elif fmt == "free":
        is_free = True
    else:
        is_free = source_path.endswith((".f90", ".F90", ".f95", ".F95", ".f03", ".F03", ".f08", ".F08"))

    try:
        syntax_program = parse_token_dag(
            dag, source_path=source_path, free_format=is_free)
        native_slot_sources: list[Any] = []
        native_type_selector_sources: list[Any] = []
        native_expression_list_sources: list[Any] = []
        source_program = build_source_program(
            syntax_program, bundle, dag, native_slot_sources=native_slot_sources,
            native_type_selector_sources=native_type_selector_sources,
            native_expression_list_sources=native_expression_list_sources)
    except (ParseError, ValueError) as error:
        failed = {
            "id": finfo["id"],
            "source_path": source_path,
            "status": "error",
            "errors": [str(error)],
        }
        if inline_dag is not None:
            failed["source_token_dag"] = inline_dag
        return failed
    has_guarded_choices = any(
        isinstance(item, GuardedSyntaxChoice) for item in syntax_program.items)
    if not include_checkpoint:
        units = (
            [] if has_guarded_choices
            else [_summarize_unit_for_parse_json(item) for item in syntax_program.items]
        )
        result = {
            "units": units,
            "errors": [],
            "diagnostics": [],
            "warnings": [],
            "status": "ok",
            "id": finfo["id"],
            "source_path": source_path,
            "flags": finfo.get("flags", {}),
            "has_guarded_choices": has_guarded_choices,
        }
        if live_source_programs_out is not None:
            live_source_programs_out[str(finfo["id"])] = source_program
        return result
    has_inner_choices = (
        not has_guarded_choices and _source_program_has_choices(source_program))
    need_shell_refs = include_checkpoint or has_inner_choices
    if not need_shell_refs:
        from alforce.ast_nodes import ast_node_to_dict
        units = (
            [] if has_guarded_choices
            else [ast_node_to_dict(item) for item in syntax_program.items]
        )
        result = {
            "units": units,
            "errors": [],
            "diagnostics": [],
            "warnings": [],
            "status": "ok",
            "id": finfo["id"],
            "source_path": source_path,
            "flags": finfo.get("flags", {}),
            "has_guarded_choices": has_guarded_choices,
        }
        if live_source_programs_out is not None:
            live_source_programs_out[str(finfo["id"])] = source_program
        return result
    source_program_data = source_program_to_data(source_program)
    source_references = _source_syntax_references(
        source_program_data, native_slot_sources, syntax_program.items,
        native_type_selector_sources, native_expression_list_sources,
        source_program.guard_domain, source_program=source_program)
    if has_guarded_choices:
        result = {
            "units": [],
            "errors": [],
            "diagnostics": [],
            "warnings": [],
            "status": "ok",
        }
    else:
        from alforce.ast_nodes import ast_node_to_dict
        units = [ast_node_to_dict(item, source_references)
                 for item in syntax_program.items]
        validate_source_syntax_references(
            units, source_program_data, source_references.native_node_refs,
            source_references.native_field_refs,
            source_references.native_interface_ref_paths)
        result = {
            "units": units,
            "errors": [],
            "diagnostics": [],
            "warnings": [],
            "status": "ok",
        }
    result["id"] = finfo["id"]
    result["source_path"] = source_path
    result["flags"] = finfo.get("flags", {})
    result["has_guarded_choices"] = has_guarded_choices
    result["guarded_syntax"] = {
        "record": "SourceProgramSyntaxView", "source_program": "source_program",
        "source": list(source_program.source_id.key),
    }
    if include_checkpoint:
        result["source_program"] = source_program_data
        if bundle_data is not None:
            result["source_event_bundle"] = bundle_data
        if inline_dag is not None:
            result["source_token_dag"] = inline_dag
    if live_source_programs_out is not None:
        live_source_programs_out[str(finfo["id"])] = source_program
    return result


def _parse_file_pool_worker(
    task: dict | tuple[dict, Any, list[str], str],
) -> tuple[dict, Any]:
    """Pool entry: parse one preprocessed file and return (lightweight result, SourceProgram)."""
    if isinstance(task, tuple):
        finfo, live_bd, default_include_dirs, default_fc = task
    else:
        finfo = task
        live_bd = None
        default_include_dirs = []
        default_fc = "gfortran"
    fid = str(finfo.get("id", ""))
    if live_bd is None and "source_token_dag" not in finfo:
        from alforce.steps.step2_preproc import _resolve_and_build_models
        b_obj, d_obj, _ = _resolve_and_build_models(
            {
                "id": finfo["id"],
                "path": finfo["source_path"],
                "flags": finfo.get("flags", {}),
                "external_macro_candidate_sets": finfo.get("external_macro_candidate_sets", []),
            },
            default_include_dirs, default_fc,
        )
        live_bd = (b_obj, d_obj)
    progs_out: dict[str, Any] = {}
    res = _parse_file_worker_live(
        finfo, live_bundle_dag=live_bd, live_source_programs_out=progs_out,
        include_checkpoint=False,
    )
    return res, progs_out.get(fid)


def parse_file_to_source_program(
    source_path: str,
    include_dirs: list[str],
    compiler: str,
) -> Any | None:
    """Preprocess and parse *source_path* directly into a validated SourceProgram."""
    from alforce.steps.step2_preproc import _build_source_models

    bundle, dag, is_free = _build_source_models(
        source_path,
        include_dirs,
        fc=compiler,
        fixed_format=None,
        candidate_records=[],
    )
    if dag.diagnostics:
        return None
    syntax_program = parse_token_dag(dag, source_path=source_path, free_format=is_free)
    return build_source_program(syntax_program, bundle, dag)


_NON_CHOICE_RECORDS: frozenset[str] = frozenset((
    "SourceRef", "SourceEpochRegistryRef", "NodeID", "GuardID", "SourceSpan",
    "OriginID", "FileID", "ExpansionID", "MacroEpochID", "MacroEpochAnchor",
    "SourceToken", "SourceTokenSlice", "SourceNameSyntax", "SourceScalarValue",
    "NoSourceValue", "NoSourceDiagnostic", "SourceSyntaxDiagnostic",
    "NoActualKeyword", "ActualKeywordToken", "SourceChild",
    "SourceNodeKind", "SourceSyntaxClass", "SourceFieldName",
    "SourceLiteralKindSyntax", "SourceTypeSelectorKind",
    "SourceTypeParameterKeywordSyntax", "SourceTypeParameterMarkerSyntax",
))


def _freeze_node_id_ref(nid: Any) -> Any:
    if (isinstance(nid, dict) and len(nid) == 3 and nid.get("record") == "NodeID"
            and "origin" in nid and "structural_path" in nid):
        orig = nid["origin"]
        if (isinstance(orig, dict) and len(orig) == 3
                and orig.get("record") == "SourceRef"
                and "index" in orig and "kind" in orig):
            return (
                ("origin", (("index", orig["index"]), ("kind", orig["kind"]), ("record", "SourceRef"))),
                ("record", "NodeID"),
                ("structural_path", tuple(nid["structural_path"])),
            )
    return freeze_data(nid)


def _expand_checkpoint_refs(
    value: Any, checkpoint_rows: list[Any], cache: dict[int, Any],
) -> Any:
    if isinstance(value, dict) and value.get("record") == "SourceRef":
        index = value.get("index")
        if type(index) is not int or not 0 <= index < len(checkpoint_rows):
            raise ValueError("SourceProgram contains an invalid OriginID reference")
        cached = cache.get(index)
        if cached is not None:
            return cached
        expanded = _expand_checkpoint_refs(checkpoint_rows[index], checkpoint_rows, cache)
        cache[index] = expanded
        return expanded
    if isinstance(value, dict):
        return {key: _expand_checkpoint_refs(item, checkpoint_rows, cache)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_expand_checkpoint_refs(item, checkpoint_rows, cache) for item in value]
    return value


def _freeze_expanded_refs(
    value: Any, checkpoint_rows: list[Any], cache: dict[int, Any],
) -> Any:
    if isinstance(value, dict):
        rec = value.get("record")
        if rec == "SourceRef":
            index = value.get("index")
            if type(index) is not int or not 0 <= index < len(checkpoint_rows):
                raise ValueError("SourceProgram contains an invalid OriginID reference")
            cached = cache.get(index)
            if cached is not None:
                return cached
            frozen = _freeze_expanded_refs(checkpoint_rows[index], checkpoint_rows, cache)
            cache[index] = frozen
            return frozen
        if rec == "NodeID" and len(value) == 3 and "origin" in value and "structural_path" in value:
            return (
                ("origin", _freeze_expanded_refs(value["origin"], checkpoint_rows, cache)),
                ("record", "NodeID"),
                ("structural_path", tuple(value["structural_path"])),
            )
        if rec == "OriginID" and len(value) == 4 and "expansion_id" in value and "file_id" in value and "source_span" in value:
            return (
                ("expansion_id", _freeze_expanded_refs(value["expansion_id"], checkpoint_rows, cache)),
                ("file_id", _freeze_expanded_refs(value["file_id"], checkpoint_rows, cache)),
                ("record", "OriginID"),
                ("source_span", _freeze_expanded_refs(value["source_span"], checkpoint_rows, cache)),
            )
        if rec == "SourceSpan" and len(value) == 5 and "start_line" in value and "start_column" in value and "end_line" in value and "end_column" in value:
            return (
                ("end_column", value["end_column"]),
                ("end_line", value["end_line"]),
                ("record", "SourceSpan"),
                ("start_column", value["start_column"]),
                ("start_line", value["start_line"]),
            )
        if rec == "FileID" and len(value) == 2 and "key" in value:
            return (
                ("key", tuple(value["key"])),
                ("record", "FileID"),
            )
        if rec == "ExpansionID" and len(value) == 4 and "caller" in value and "include_origin_key" in value and "source_ordinal" in value:
            return (
                ("caller", _freeze_expanded_refs(value["caller"], checkpoint_rows, cache)),
                ("include_origin_key", tuple(value["include_origin_key"])),
                ("record", "ExpansionID"),
                ("source_ordinal", value["source_ordinal"]),
            )
        return tuple(sorted(
            (key, _freeze_expanded_refs(item, checkpoint_rows, cache))
            for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_expanded_refs(item, checkpoint_rows, cache) for item in value)
    return value


def _tupleize_list(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_tupleize_list(item) for item in value)
    return value


def _guard_from_data(value: dict[str, Any]) -> Any:
    from alforce.hir.semantic_values import GuardID
    if value.get("record") != "GuardID" or "expression_key" not in value:
        raise ValueError("SourceChoice contains a malformed serialized GuardID")
    return GuardID(_tupleize_list(value["expression_key"]))


def _copy_sequences(item: Any) -> Any:
    if isinstance(item, list):
        return [_copy_sequences(child) for child in item]
    if isinstance(item, tuple):
        return tuple(_copy_sequences(child) for child in item)
    if isinstance(item, dict):
        return {key: _copy_sequences(child) for key, child in item.items()}
    return item


_PRIMITIVE_WALK_TYPES = frozenset((type(None), str, int, float, bool, bytes))
_DC_WALK_FIELDS: dict[type, tuple[str, ...] | None] = {}


def collect_visible_slot_paths(
    roots: tuple[Any, ...],
    owned_by_id: dict[int, list[tuple[Any, str, tuple[str | int, ...], dict[str, Any]]]],
    list_by_id: dict[int, list[tuple[Any, dict[str, Any]]]],
    field_cand_by_id: dict[int, list[tuple[Any, dict[str, Any], str | None]]],
    iface_by_id: dict[int, list[tuple[Any, dict[str, Any]]]],
    native_by_id: dict[int, list[tuple[Any, dict[str, Any]]]],
    native_node_refs: dict[tuple[str | int, ...], tuple],
    native_field_refs: dict[tuple[str | int, ...], tuple],
    native_interface_ref_paths: dict[tuple[str | int, ...], tuple],
) -> None:
    from alforce.hir.source_model import SourceFieldValueChoice
    prim_types = _PRIMITIVE_WALK_TYPES
    dc_walk_fields = _DC_WALK_FIELDS
    has_owned = bool(owned_by_id)
    has_list = bool(list_by_id)
    has_cand = bool(field_cand_by_id)
    has_iface = bool(iface_by_id)
    has_native = bool(native_by_id)
    pending: list[tuple[Any, tuple[str | int, ...]]] = [
        (root, (index,)) for index, root in enumerate(roots)
    ]
    while pending:
        value, path = pending.pop()
        vtype = type(value)
        if vtype in prim_types:
            continue
        vid = id(value)
        if has_owned:
            for owner, field_name, field_path, reference in owned_by_id.get(vid, ()):
                if value is owner:
                    target_path = (*path, field_name, *field_path)
                    if target_path in native_node_refs:
                        raise ValueError("native owned field has duplicate shell references")
                    native_node_refs[target_path] = freeze_data(reference["node_id"])
        if has_list:
            for owner, reference in list_by_id.get(vid, ()):
                if value is owner:
                    target_path = (*path, "indices")
                    if target_path in native_field_refs:
                        raise ValueError("native list field has duplicate shell owners")
                    native_field_refs[target_path] = (
                        freeze_data(reference["node_id"]), freeze_data(reference["field_key"]))
        if has_cand:
            cand_bucket = field_cand_by_id.get(vid, ())
            for owner, reference, selector_field_name in cand_bucket:
                if value is owner:
                    if selector_field_name is None:
                        dynamic_refs = [entry for entry in cand_bucket
                                        if entry[0] is owner and entry[2] is None]
                        index = next(i for i, entry in enumerate(dynamic_refs)
                                     if entry[1] is reference)
                        target_path = (*path, "native_type_selector_refs", index)
                    else:
                        target_path = (*path, selector_field_name)
                    if target_path in native_field_refs:
                        raise ValueError("native selector field has duplicate shell owners")
                    native_field_refs[target_path] = (
                        freeze_data(reference["node_id"]),
                        freeze_data(reference["field_key"]))
        if has_iface:
            iface_bucket = iface_by_id.get(vid, ())
            for entry_index, (owner, reference) in enumerate(iface_bucket):
                if value is owner:
                    owner_index = sum(1 for previous_owner, _ in
                                      iface_bucket[:entry_index]
                                      if previous_owner is owner)
                    target_path = (*path, "native_type_selector_refs", owner_index)
                    if target_path in native_interface_ref_paths:
                        raise ValueError("interface selector site ref has duplicate shell owner")
                    native_interface_ref_paths[target_path] = (
                        freeze_data(reference["node_id"]),
                        freeze_data(reference["field_key"]),
                        freeze_data(reference["site_anchor"]))
        if has_native:
            matches = [reference for projected, reference in native_by_id.get(vid, ())
                       if projected is value]
            if matches:
                if len(matches) != 1:
                    raise ValueError("native slot projection occurs at multiple source-shell fields")
                reference = matches[0]
                if reference["record"] == "SourceProgramNodeRef":
                    if path in native_node_refs:
                        raise ValueError("native NodeRef has multiple compatibility-shell fields")
                    native_node_refs[path] = freeze_data(reference["node_id"])
                continue
        if vtype is GuardedSyntaxChoice or vtype is SourceFieldValueChoice:
            continue
        if vtype is list or vtype is tuple:
            for index, child in enumerate(value):
                if type(child) not in prim_types:
                    pending.append((child, (*path, index)))
        elif vtype is dict:
            for key, child in value.items():
                if type(child) not in prim_types:
                    pending.append((child, (*path, key)))
        else:
            fnames = dc_walk_fields.get(vtype)
            if fnames is None and vtype not in dc_walk_fields:
                if is_dataclass(value):
                    fnames = tuple(f.name for f in fields(vtype) if f.name != "node_type")
                dc_walk_fields[vtype] = fnames
            if fnames is not None:
                for fname in fnames:
                    child = getattr(value, fname)
                    if type(child) not in prim_types:
                        pending.append((child, (*path, fname)))
                dc_dict = getattr(value, "__dict__", None)
                if dc_dict:
                    dc_f = value.__dataclass_fields__
                    for key, child in dc_dict.items():
                        if key not in dc_f and key != "node_type" and type(child) not in prim_types:
                            pending.append((child, (*path, key)))


def _freeze_expansion_id_direct(eid: Any) -> Any:
    if eid is None:
        return None
    return (
        ("caller", _freeze_expansion_id_direct(eid.caller)),
        ("include_origin_key", tuple(eid.include_origin_key)),
        ("record", "ExpansionID"),
        ("source_ordinal", eid.source_ordinal),
    )


def _freeze_origin_direct(origin: Any) -> tuple[Any, ...]:
    ss = origin.source_span
    return (
        ("expansion_id", _freeze_expansion_id_direct(origin.expansion_id)),
        ("file_id", (("key", tuple(origin.file_id.key)), ("record", "FileID"))),
        ("record", "OriginID"),
        ("source_span", (
            ("end_column", ss.end_column),
            ("end_line", ss.end_line),
            ("record", "SourceSpan"),
            ("start_column", ss.start_column),
            ("start_line", ss.start_line),
        )),
    )


def _source_program_has_choices(source_program: Any) -> bool:
    from alforce.hir.source_model import SourceConditionalArmEvent
    gd = source_program.guard_domain
    if gd.atoms or gd.unknowns or source_program.macro_invocations:
        return True
    for sf in source_program.files:
        for ev in sf.events:
            if type(ev.payload) is SourceConditionalArmEvent:
                return True
    return False


def _source_syntax_references(
    data: dict[str, Any],
    native_slot_sources: list[tuple[Any, Any]] | None = None,
    carrier_roots: tuple[Any, ...] = (),
    native_type_selector_sources: list[tuple[Any, Any, Any]] | None = None,
    native_expression_list_sources: list[tuple[Any, Any, Any]] | None = None,
    guard_domain: Any | None = None,
    *,
    source_program: Any = None,
) -> "_SourceSyntaxReferenceEncoder":
    """Legacy AST shells reference canonical source fields instead of copying them."""
    from alforce.hir.source_model import (
        SourceChild, SourceChoice, SourceFieldValueChoice,
    )
    from alforce.hir.guards import GuardArena
    references: dict[tuple, dict[str, Any]] = {}
    choices: dict[tuple, tuple[Any, dict[str, Any]]] = {}
    native_references: list[tuple[Any, dict[str, Any]]] = []
    native_owned_node_refs: list[
        tuple[Any, str, tuple[str | int, ...], dict[str, Any]]
    ] = []
    native_node_refs: dict[tuple[str | int, ...], tuple] = {}
    native_field_ref_candidates: list[tuple[Any, dict[str, Any], str | None]] = []
    native_field_refs: dict[tuple[str | int, ...], tuple] = {}
    native_selector_owner_refs: list[tuple[Any, str | None, dict[str, Any]]] = []
    native_list_owner_refs: list[tuple[Any, dict[str, Any]]] = []
    native_interface_site_refs: list[tuple[Any, dict[str, Any]]] = []
    native_interface_ref_paths: dict[tuple[str | int, ...], tuple] = {}

    checkpoint_rows = data.get("checkpoint", {}).get("records", [])
    expanded_refs_cache: dict[int, Any] = {}
    frozen_refs_cache: dict[int, Any] = {}
    proof_arena = (GuardArena.from_snapshot(guard_domain)
                   if guard_domain is not None else None)

    if source_program is None or _source_program_has_choices(source_program):
        pending: list[Any] = [
            *data["nodes"],
            *(f.get("root_items", []) for f in data.get("files", [])),
        ]
        while pending:
            value = pending.pop()
            if isinstance(value, list):
                for child in value:
                    if isinstance(child, (dict, list)):
                        pending.append(child)
            elif isinstance(value, dict):
                rec = value.get("record")
                if rec == "SourceFieldValueChoice":
                    node_id = value["node_id"]
                    reference = {
                        "record": "SourceProgramFieldRef", "source_program": "source_program",
                        "source": list(data["source_id"]["key"]), "node_id": node_id,
                    }
                    path = tuple(node_id["structural_path"])
                    if path in references and references[path] != reference:
                        raise ValueError("source field path has conflicting canonical identities")
                    references[path] = reference
                elif rec == "SourceChoice":
                    reference = {
                        "record": "SourceProgramChoiceRef", "source_program": "source_program",
                        "source": list(data["source_id"]["key"]),
                        "choice_key": {
                            "continuation_key": value["continuation_key"],
                            "source_guard": value["source_guard"],
                            "alternatives": [{"arm_id": arm["arm_id"], "guard": arm["guard"]}
                                             for arm in value["alternatives"]],
                        },
                    }
                    # Canonicalize checkpoint SourceRefs before comparing branch
                    # identity. Two syntax ports can point to distinct child
                    # payload records while naming the same source-arm choice.
                    key = freeze_data(_expand_checkpoint_refs(
                        reference["choice_key"], checkpoint_rows, expanded_refs_cache))
                    previous = choices.get(key)
                    if previous is not None:
                        previous_record, previous_reference = previous
                        previous_identity = freeze_data(_expand_checkpoint_refs({
                            "continuation_key": previous_record["continuation_key"],
                            "source_guard": previous_record["source_guard"],
                            "alternatives": [{
                                "arm_id": arm["arm_id"], "guard": arm["guard"],
                            } for arm in previous_record["alternatives"]],
                        }, checkpoint_rows, expanded_refs_cache))
                        if previous_identity != key or previous_reference != reference:
                            raise ValueError(
                                "source choice key has conflicting canonical identity")
                        # A source choice identity names the branch selection, not
                        # the field payload. The same DAG choice can therefore
                        # occur in multiple syntax fields whose alternatives point
                        # at different SourceNodes (for example expression ports
                        # and their written-syntax ports). Keep one canonical
                        # branch reference after proving the complete identity.
                    else:
                        choices[key] = (value, reference)
                if rec not in _NON_CHOICE_RECORDS:
                    for child in value.values():
                        if isinstance(child, (dict, list)):
                            pending.append(child)

    frozen_origin_cache: dict[Any, Any] = {}

    def _freeze_node_id(node_id: Any) -> tuple[Any, ...]:
        origin = node_id.origin
        frozen_origin = frozen_origin_cache.get(origin)
        if frozen_origin is None:
            frozen_origin = _freeze_origin_direct(origin)
            frozen_origin_cache[origin] = frozen_origin
        return (
            ("origin", frozen_origin),
            ("record", "NodeID"),
            ("structural_path", tuple(node_id.structural_path)),
        )

    need_node_candidates = bool(native_type_selector_sources) or any(
        isinstance(sv, SourceChild) for _s, sv in (native_slot_sources or ())
    )
    node_candidates: dict[tuple, list[dict[str, Any]]] = {}
    if need_node_candidates:
        if source_program is not None and len(source_program.nodes) == len(data["nodes"]):
            for sn, node in zip(source_program.nodes, data["nodes"]):
                key = _freeze_node_id(sn.node_id)
                node_candidates.setdefault(key, []).append(node)
        else:
            for node in data["nodes"]:
                key = _freeze_expanded_refs(node["node_id"], checkpoint_rows, frozen_refs_cache)
                node_candidates.setdefault(key, []).append(node)
    for slot, source_value in native_slot_sources or ():
        if isinstance(source_value, SourceChild):
            candidates = node_candidates.get(
                _freeze_node_id(source_value.node_id), [])
            if len(candidates) != 1:
                raise ValueError("native slot SourceChild has no unique exact SourceNode")
            reference = {
                "record": "SourceProgramNodeRef", "source_program": "source_program",
                "source": list(data["source_id"]["key"]),
                "node_id": candidates[0]["node_id"],
            }
        elif isinstance(source_value, SourceFieldValueChoice):
            try:
                reference = references[source_value.node_id.structural_path]
            except KeyError as error:
                raise ValueError("native slot field choice has no exact SourceProgram record") from error
        elif isinstance(source_value, SourceChoice):
            key = freeze_data(_expand_checkpoint_refs(
                _source_choice_key(source_value), checkpoint_rows, expanded_refs_cache))
            candidates = [reference for _record, reference in choices.values()
                          if freeze_data(_expand_checkpoint_refs(
                              reference["choice_key"], checkpoint_rows, expanded_refs_cache)) == key]
            if len(candidates) != 1:
                raise ValueError("native slot SourceChoice has no unique exact SourceProgram record")
            reference = candidates[0]
        else:
            raise ValueError(
                f"native slot root cannot be represented in the shell: {type(source_value).__name__}")
        if slot.slot.owner is not None:
            field_key = slot.slot.field_key
            owner_type = type(slot.slot.owner).__name__
            path_is_registered = (
                field_key == "dimension" and bool(slot.slot.field_path)
                or owner_type == "InterfaceBlock"
                and field_key == "proc_param_dims"
                and bool(slot.slot.field_path)
                or field_key not in {"dimension", "proc_param_dims"}
                and not slot.slot.field_path)
            if (field_key is None
                    or not is_dataclass(slot.slot.owner)
                    or field_key not in slot.slot.owner.__dataclass_fields__
                    or not path_is_registered):
                raise ValueError("native expression slot has an unregistered owner field")
            native_owned_node_refs.append((
                slot.slot.owner, field_key, slot.slot.field_path, reference))
        else:
            native_references.append((slot.slot.projected, reference))

    for slot, node_id, _selector in native_type_selector_sources or ():
        node_key = _freeze_node_id(node_id)
        candidates = node_candidates.get(node_key, [])
        field_key = slot.slot.field_key
        if len(candidates) != 1 or field_key not in {
                "kind_selector", "return_kind_selector", "length_selector",
                "return_length_selector", "proc_return_kind_selector"}:
            raise ValueError("native type selector has no unique registered SourceProgram field")
        if field_key == "proc_return_kind_selector":
            if slot.slot.owner is None or slot.slot.site_anchor is None:
                raise ValueError("interface selector reference lacks its exact owner/site anchor")
            from alforce.hir.source_model import SourceNameSyntax
            site_anchor = SourceNameSyntax(
                slot.slot.site_anchor.token.value,
                slot.slot.site_anchor.token.source_slices)
            reference = {
                "record": "SourceProgramTypeSelectorSiteRef",
                "source_program": "source_program",
                "source": list(data["source_id"]["key"]),
                "node_id": candidates[0]["node_id"],
                "field_key": ["proc_return_kind_selectors"],
                "site_anchor": _inline_record_data(site_anchor),
            }
            native_interface_site_refs.append((slot.slot.owner, reference))
            continue
        reference = {
            "record": "SourceProgramFieldRef", "source_program": "source_program",
            "source": list(data["source_id"]["key"]),
            "node_id": candidates[0]["node_id"],
            "field_key": ["proc_return_kind_selectors"
                          if field_key == "proc_return_kind_selector" else field_key],
        }
        if slot.slot.owner is None:
            raise ValueError("native type selector field reference lacks its exact AST owner")
        owner_type = type(slot.slot.owner).__name__
        compatibility_field = (
            "kind_expr" if field_key == "kind_selector"
            and owner_type != "TypeMember" else
            "return_kind" if field_key == "return_kind_selector" else
            "length_expr" if field_key == "length_selector"
            and owner_type in {"Declaration", "TypeMember"} else
            "char_len" if field_key == "length_selector"
            and owner_type == "VariableInfo" else None)
        if (compatibility_field is None
                and field_key != "return_length_selector"
                and not (owner_type == "TypeMember"
                         and field_key == "kind_selector")
                and not (owner_type == "Allocate"
                         and field_key == "length_selector")):
            raise ValueError("interface selector requires its registered site-anchor shell")
        native_field_ref_candidates.append((slot.slot.owner, reference, compatibility_field))
        native_selector_owner_refs.append((slot.slot.owner, compatibility_field, reference))

    for slot, node_id, _source_value in native_expression_list_sources or ():
        node_key = _freeze_node_id(node_id)
        candidates = node_candidates.get(node_key, [])
        if (len(candidates) != 1 or slot.slot.field_key != "indices"
                or type(slot.slot.owner) is dict
                and slot.slot.owner.get("__type__") != "MemberArrayRef"
                or not is_dataclass(slot.slot.owner)
                and type(slot.slot.owner) is not dict):
            raise ValueError("native expression-list slot has no unique registered source field")
        reference = {
            "record": "SourceProgramFieldRef", "source_program": "source_program",
            "source": list(data["source_id"]["key"]),
            "node_id": candidates[0]["node_id"],
            "field_key": ["indices"],
        }
        native_list_owner_refs.append((slot.slot.owner, reference))

    owned_by_id: dict[int, list[tuple[Any, str, tuple[str | int, ...], dict[str, Any]]]] = {}
    for _entry_o in native_owned_node_refs:
        owned_by_id.setdefault(id(_entry_o[0]), []).append(_entry_o)
    list_by_id: dict[int, list[tuple[Any, dict[str, Any]]]] = {}
    for _entry_l in native_list_owner_refs:
        list_by_id.setdefault(id(_entry_l[0]), []).append(_entry_l)
    field_cand_by_id: dict[int, list[tuple[Any, dict[str, Any], str | None]]] = {}
    for _entry_fc in native_field_ref_candidates:
        field_cand_by_id.setdefault(id(_entry_fc[0]), []).append(_entry_fc)
    iface_by_id: dict[int, list[tuple[Any, dict[str, Any]]]] = {}
    for _entry_if in native_interface_site_refs:
        iface_by_id.setdefault(id(_entry_if[0]), []).append(_entry_if)
    native_by_id: dict[int, list[tuple[Any, dict[str, Any]]]] = {}
    for _entry_n in native_references:
        native_by_id.setdefault(id(_entry_n[0]), []).append(_entry_n)
    sel_owner_by_id: dict[int, list[tuple[Any, str | None, dict[str, Any]]]] = {}
    for _entry_so in native_selector_owner_refs:
        sel_owner_by_id.setdefault(id(_entry_so[0]), []).append(_entry_so)

    collect_visible_slot_paths(
        carrier_roots,
        owned_by_id, list_by_id, field_cand_by_id, iface_by_id, native_by_id,
        native_node_refs, native_field_refs, native_interface_ref_paths)

    return _SourceSyntaxReferenceEncoder(
        owned_by_id=owned_by_id,
        list_by_id=list_by_id,
        iface_by_id=iface_by_id,
        native_by_id=native_by_id,
        sel_owner_by_id=sel_owner_by_id,
        references=references,
        choices=choices,
        proof_arena=proof_arena,
        native_node_refs=native_node_refs,
        native_field_refs=native_field_refs,
        native_interface_ref_paths=native_interface_ref_paths,
    )


def _guard_data(guard: Any) -> dict[str, Any]:
    return _inline_record_data(guard)


def _origin_data(origin: Any) -> dict[str, Any]:
    return _inline_record_data(origin)


def _source_choice_key(choice: Any) -> dict[str, Any]:
    return {
        "continuation_key": _inline_record_data(choice.continuation_key),
        "source_guard": _inline_record_data(choice.source_guard),
        "alternatives": [{
            "arm_id": _inline_record_data(arm.arm_id),
            "guard": _inline_record_data(arm.guard),
        } for arm in choice.alternatives],
    }


def _inline_record_data(value: Any) -> Any:
    from dataclasses import fields, is_dataclass
    from enum import Enum
    if isinstance(value, Enum):
        return {"record": type(value).__name__, "value": value.value}
    if is_dataclass(value):
        return {"record": type(value).__name__, **{
            field.name: _inline_record_data(getattr(value, field.name))
            for field in fields(value)}}
    if isinstance(value, tuple):
        return [_inline_record_data(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class _SourceSyntaxReferenceEncoder:
    owned_by_id: dict[int, list[tuple[Any, str, tuple[str | int, ...], dict[str, Any]]]]
    list_by_id: dict[int, list[tuple[Any, dict[str, Any]]]]
    iface_by_id: dict[int, list[tuple[Any, dict[str, Any]]]]
    native_by_id: dict[int, list[tuple[Any, dict[str, Any]]]]
    sel_owner_by_id: dict[int, list[tuple[Any, str | None, dict[str, Any]]]]
    references: dict[tuple, dict[str, Any]]
    choices: dict[tuple, tuple[Any, dict[str, Any]]]
    proof_arena: Any
    native_node_refs: dict[tuple[str | int, ...], tuple]
    native_field_refs: dict[tuple[str | int, ...], tuple]
    native_interface_ref_paths: dict[tuple[str | int, ...], tuple]

    def __call__(self, value: Any) -> Any:
        from alforce.hir.source_model import SourceFieldValueChoice
        from alforce.hir.guards import Proof
        vid = id(value)
        owned_refs = [(field_name, field_path, reference)
                      for owner, field_name, field_path, reference
                      in self.owned_by_id.get(vid, ()) if owner is value]
        for field_name, field_path, reference in owned_refs:
            if is_dataclass(value) and field_name in value.__dataclass_fields__:
                target = _copy_sequences(getattr(value, field_name))
                setattr(value, field_name, target)
            elif type(value) is dict and field_name in value:
                target = value[field_name]
            else:
                raise ValueError("native expression owner has no registered shell field")
            if not field_path:
                if is_dataclass(value):
                    setattr(value, field_name, reference)
                else:
                    value[field_name] = reference
                continue
            for path_part in field_path[:-1]:
                if isinstance(path_part, int) and isinstance(target, list) \
                        and 0 <= path_part < len(target):
                    target = target[path_part]
                elif isinstance(path_part, str) and isinstance(target, dict) \
                        and path_part in target:
                    target = target[path_part]
                else:
                    raise ValueError("native expression field path is outside its shell owner")
            last = field_path[-1]
            if isinstance(last, int) and isinstance(target, list) \
                    and 0 <= last < len(target):
                target[last] = reference
            elif isinstance(last, str) and isinstance(target, dict) \
                    and last in target:
                target[last] = reference
            else:
                raise ValueError("native expression field path is outside its shell owner")
        list_refs = [reference for owner, reference in self.list_by_id.get(vid, ())
                     if owner is value]
        if list_refs:
            if len(list_refs) != 1:
                raise ValueError("native list owner has multiple field references")
            reference = list_refs[0]
            if type(value) is dict:
                value["indices"] = reference
            elif is_dataclass(value) and "indices" in value.__dataclass_fields__:
                setattr(value, "indices", reference)
            else:
                raise ValueError("native list owner has no registered shell field")
            return value
        interface_refs = [reference for owner, reference in self.iface_by_id.get(vid, ())
                          if owner is value]
        if interface_refs:
            if len(interface_refs) != len({freeze_data(ref["site_anchor"])
                                           for ref in interface_refs}):
                raise ValueError("interface selector owner repeats a site anchor")
            setattr(value, "native_type_selector_refs", interface_refs)
            return value
        selector_owners = [entry for entry in self.sel_owner_by_id.get(vid, ())
                           if entry[0] is value]
        if selector_owners:
            direct_refs = [(field_name, reference)
                           for _owner, field_name, reference in selector_owners
                           if field_name is not None]
            dynamic_refs = [reference for _owner, field_name, reference in selector_owners
                            if field_name is None]
            direct_names = [field_name for field_name, _reference in direct_refs]
            if len(direct_names) != len(set(direct_names)):
                raise ValueError("AST selector owner repeats a native field record")
            if direct_refs and (not is_dataclass(value)
                                or any(field_name not in value.__dataclass_fields__
                                       for field_name, _reference in direct_refs)):
                raise ValueError("native selector owner has no registered AST carrier field")
            for field_name, reference in direct_refs:
                setattr(value, field_name, reference)
            if dynamic_refs:
                if type(value).__name__ not in {"Function", "Allocate", "TypeMember"}:
                    raise ValueError(
                        "dynamic selector refs are only registered for Function or Allocate")
                setattr(value, "native_type_selector_refs", dynamic_refs)
            return value
        if isinstance(value, SourceFieldValueChoice):
            return self.references[value.node_id.structural_path]
        if isinstance(value, GuardedSyntaxChoice):
            syntax_guards = tuple(_guard_data(arm.guard)
                                  for arm in value.alternatives)
            candidates = []
            proof_arena = self.proof_arena
            for record, reference in self.choices.values():
                if tuple(record["continuation_key"]) != value.continuation_key:
                    continue
                active_guards = tuple(
                    arm["guard"] for arm in record["alternatives"]
                    if (proof_arena is None
                        or proof_arena.satisfiable(
                            _guard_from_data(arm["guard"])) is not Proof.NO))
                if (len(active_guards) == len(syntax_guards)
                        and all(freeze_data(candidate_guard) == freeze_data(syntax_guard)
                                for candidate_guard, syntax_guard in zip(
                                    active_guards, syntax_guards))):
                    candidates.append(reference)
            if len(candidates) != 1:
                raise ValueError("guarded syntax choice has no unique SourceProgram choice record")
            return candidates[0]
        matches = [reference for projected, reference in self.native_by_id.get(vid, ())
                   if projected is value]
        if matches:
            if len(matches) != 1:
                raise ValueError("native expression has multiple exact source slots")
            return matches[0]
        return value


def _expand_checkpoint_refs_checked(
    value: Any,
    checkpoint_records: list[Any],
    cache: dict[int, Any],
    active: frozenset[int] = frozenset(),
) -> Any:
    if isinstance(value, dict) and value.get("record") == "SourceRef":
        index = value.get("index")
        if type(index) is not int or not 0 <= index < len(checkpoint_records):
            raise ValueError("interface selector contains an invalid source reference")
        if index in active:
            raise ValueError("interface selector source references contain a cycle")
        if not active:
            cached = cache.get(index)
            if cached is not None:
                return cached
        expanded = _expand_checkpoint_refs_checked(
            checkpoint_records[index], checkpoint_records, cache,
            active | frozenset((index,)))
        if not active:
            cache[index] = expanded
        return expanded
    if isinstance(value, dict):
        return {key: _expand_checkpoint_refs_checked(child, checkpoint_records, cache, active)
                for key, child in value.items()}
    if isinstance(value, list):
        return [_expand_checkpoint_refs_checked(child, checkpoint_records, cache, active)
                for child in value]
    return value


def _matching_selector_site(
    item: Any,
    expected_anchor: Any,
    checkpoint_records: list[Any],
    cache: dict[int, Any],
) -> bool:
    if isinstance(item, dict):
        if item.get("record") == "SourceRef":
            item = _expand_checkpoint_refs_checked(item, checkpoint_records, cache)
        if (isinstance(item, dict)
                and item.get("record") == "SourceTypeSelectorSiteSyntax"
                and freeze_data(_expand_checkpoint_refs_checked(
                    item.get("site_anchor"), checkpoint_records, cache))
                == expected_anchor):
            return True
        if isinstance(item, dict):
            return any(_matching_selector_site(child, expected_anchor, checkpoint_records, cache)
                       for child in item.values())
    if isinstance(item, list):
        return any(_matching_selector_site(child, expected_anchor, checkpoint_records, cache)
                   for child in item)
    return False


def validate_source_syntax_references(
    units: list[Any], source_program: dict[str, Any],
    expected_native_node_refs: dict[tuple[str | int, ...], tuple],
    expected_native_field_refs: dict[tuple[str | int, ...], tuple] | None = None,
    expected_native_interface_refs: dict[tuple[str | int, ...], tuple] | None = None,
) -> None:
    """Validate the closed compatibility-shell reference records."""
    source_key = source_program["source_id"]["key"]
    seen_native_paths: set[tuple[str | int, ...]] = set()
    seen_native_field_paths: set[tuple[str | int, ...]] = set()
    seen_native_interface_paths: set[tuple[str | int, ...]] = set()
    expected_native_field_refs = expected_native_field_refs or {}
    expected_native_interface_refs = expected_native_interface_refs or {}

    node_refs: list[tuple[tuple[str | int, ...], Any]] = []
    field_key_refs: list[tuple[tuple[str | int, ...], dict[str, Any], Any, Any]] = []
    field_val_refs: list[dict[str, Any]] = []
    choice_refs: list[dict[str, Any]] = []
    site_refs: list[tuple[tuple[str | int, ...], dict[str, Any]]] = []

    shell_pending: list[tuple[Any, tuple[str | int, ...]]] = [
        (value, (index,)) for index, value in enumerate(units)
    ]
    while shell_pending:
        value, path = shell_pending.pop()
        if isinstance(value, list):
            for index, child in enumerate(value):
                shell_pending.append((child, (*path, index)))
            continue
        if not isinstance(value, dict):
            continue
        record = value.get("record")
        if isinstance(record, str) and record.startswith("SourceProgram"):
            if set(value) - {"record", "source_program", "source", "node_id", "choice_key", "field_key", "site_anchor"}:
                raise ValueError("source syntax reference contains unknown fields")
            if value.get("source_program") != "source_program" or value.get("source") != source_key:
                raise ValueError("source syntax reference points outside its SourceProgram")
            if record == "SourceProgramNodeRef":
                if set(value) != {"record", "source_program", "source", "node_id"}:
                    raise ValueError("source node reference has an invalid schema")
                node_id = _freeze_node_id_ref(value["node_id"])
                if path in seen_native_paths:
                    raise ValueError("native expression field has duplicate NodeRefs")
                seen_native_paths.add(path)
                node_refs.append((path, node_id))
            elif record == "SourceProgramFieldRef":
                if set(value) == {"record", "source_program", "source", "node_id", "field_key"}:
                    node_id = _freeze_node_id_ref(value["node_id"])
                    field_key = freeze_data(value["field_key"])
                    if path in seen_native_field_paths:
                        raise ValueError("native selector field has duplicate compatibility refs")
                    seen_native_field_paths.add(path)
                    field_key_refs.append((path, value, node_id, field_key))
                elif set(value) == {"record", "source_program", "source", "node_id"}:
                    field_val_refs.append(value)
                else:
                    raise ValueError("source field reference has an invalid schema")
            elif record == "SourceProgramChoiceRef":
                if set(value) != {"record", "source_program", "source", "choice_key"}:
                    raise ValueError("source choice reference has an invalid schema")
                choice_refs.append(value)
            elif record == "SourceProgramTypeSelectorSiteRef":
                required = {"record", "source_program", "source", "node_id",
                            "field_key", "site_anchor"}
                if set(value) != required or value["field_key"] != [
                        "proc_return_kind_selectors"]:
                    raise ValueError("interface selector site reference has an invalid schema")
                if path in seen_native_interface_paths:
                    raise ValueError("interface selector site has duplicate compatibility refs")
                seen_native_interface_paths.add(path)
                site_refs.append((path, value))
            else:
                raise ValueError(f"unknown source syntax reference record {record}")
            continue
        if value.get("__type__") == "SyntaxChoice":
            raise ValueError("native SyntaxChoice leaked into the compatibility shell")
        for key, child in value.items():
            shell_pending.append((child, (*path, key)))

    if node_refs or field_key_refs or site_refs:
        nodes = {_freeze_node_id_ref(node["node_id"]): node for node in source_program["nodes"]}
        for path, node_id in node_refs:
            if node_id not in nodes:
                raise ValueError("source node reference targets an unknown NodeID")
            expected = expected_native_node_refs.get(path)
            if expected is None or expected != node_id:
                raise ValueError(
                    "source node reference is not attached to its exact native expression field")
        for path, value, node_id, field_key in field_key_refs:
            node = nodes.get(node_id)
            if node is None or not isinstance(value["field_key"], list):
                raise ValueError("source field reference targets an unknown node field")
            field_names = tuple(
                field["field_key"][0] for field in node.get("fields", [])
                if len(field.get("field_key", [])) == 1)
            if value["field_key"][0] not in field_names:
                raise ValueError("source field reference targets an unknown node field")
            expected_fk = expected_native_field_refs.get(path)
            if expected_fk is None or (node_id, field_key) != expected_fk:
                raise ValueError("source field reference is not attached to its exact selector owner")
        if site_refs:
            checkpoint_records = source_program.get("checkpoint", {}).get("records", [])
            expanded_ckpt_cache: dict[int, Any] = {}
            for path, value in site_refs:
                node_id = freeze_data(value["node_id"])
                node = nodes.get(node_id)
                if node is None:
                    raise ValueError("interface selector site reference targets an unknown node")
                target_field = value["field_key"][0]
                matching_fields = [field for field in node.get("fields", [])
                                   if field.get("field_key") == [target_field]]
                if len(matching_fields) != 1:
                    raise ValueError("interface selector site reference targets an unknown field")
                anchor_key = freeze_data(value["site_anchor"])
                expected_anchor = freeze_data(_expand_checkpoint_refs_checked(
                    value["site_anchor"], checkpoint_records, expanded_ckpt_cache))
                if not _matching_selector_site(
                        matching_fields[0].get("items", []),
                        expected_anchor, checkpoint_records, expanded_ckpt_cache):
                    raise ValueError("interface selector site anchor is absent from its SourceProgram field")
                expected_site = expected_native_interface_refs.get(path)
                reference_key = (node_id, freeze_data(value["field_key"]), anchor_key)
                if expected_site is None or reference_key != expected_site:
                    raise ValueError("interface selector site ref is attached to the wrong owner anchor")

    if seen_native_paths != set(expected_native_node_refs):
        raise ValueError("compatibility shell is missing an exact native expression NodeRef")
    if seen_native_field_paths != set(expected_native_field_refs):
        raise ValueError("compatibility shell is missing an exact native selector FieldRef")
    if seen_native_interface_paths != set(expected_native_interface_refs):
        raise ValueError("compatibility shell is missing an exact interface selector site ref")

    if field_val_refs or choice_refs:
        field_refs: set[tuple] = set()
        choices: set[tuple] = set()
        pending: list[Any] = [
            *source_program["nodes"],
            *(f.get("root_items", []) for f in source_program.get("files", [])),
        ]
        while pending:
            value = pending.pop()
            if isinstance(value, list):
                for child in value:
                    if isinstance(child, (dict, list)):
                        pending.append(child)
            elif isinstance(value, dict):
                rec = value.get("record")
                if field_val_refs and rec == "SourceFieldValueChoice":
                    field_refs.add(_freeze_node_id_ref(value["node_id"]))
                elif choice_refs and rec == "SourceChoice":
                    choices.add(freeze_data({
                        "continuation_key": value["continuation_key"],
                        "source_guard": value["source_guard"],
                        "alternatives": [{"arm_id": arm["arm_id"], "guard": arm["guard"]}
                                         for arm in value["alternatives"]],
                    }))
                if rec not in _NON_CHOICE_RECORDS:
                    for child in value.values():
                        if isinstance(child, (dict, list)):
                            pending.append(child)
        for value in field_val_refs:
            if freeze_data(value["node_id"]) not in field_refs:
                raise ValueError("source field reference targets an unknown field value")
        for value in choice_refs:
            if freeze_data(value["choice_key"]) not in choices:
                raise ValueError("source choice reference targets an unknown choice")

def freeze_data(value: Any) -> Any:
    if isinstance(value, dict):
        return tuple(sorted((key, freeze_data(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(freeze_data(item) for item in value)
    return value


def run_parse(
    work_dir: str,
    force: bool = False,
    jobs: int = 0,
    preproc_result: dict | None = None,
    live_preproc_models: dict[str, tuple[Any, Any]] | None = None,
    live_source_programs_out: dict[str, Any] | None = None,
) -> dict:
    """Parse all preprocessed files and hand off live SourcePrograms in memory.

    Files are independent, so they are parsed in parallel across worker
    processes (``Pool``).  Results are collected in input order so parse.json
    is byte-identical to a serial run.  Falls back to serial when only one
    worker is available or the pool cannot start.

    ``parse.json`` holds only lightweight metadata/units; heavy
    ``SourceProgram`` objects are passed to ``step6_transpile`` in memory.
    """
    setup_logging(work_dir, "step3_parse")

    handoff = pop_live_preproc(work_dir)
    live_models = live_preproc_models
    preproc = preproc_result
    if handoff is not None:
        handoff_preproc, handoff_models = handoff
        if preproc is None:
            preproc = handoff_preproc
        if live_models is None:
            live_models = handoff_models
    if preproc is None:
        preproc = read_json(work_dir, "preproc.json")
    files = preproc["files"]
    if live_models is None and any(
            not isinstance(f.get("source_token_dag"), dict) for f in files):
        raise PipelineError(
            "In-memory preproc models are not available; on-disk source "
            "checkpoints are disabled — run from preproc or earlier",
            step="parse",
        )

    default_inc = list(preproc.get("include_dirs") or [])
    default_fc = str(preproc.get("fc") or "gfortran")

    if jobs <= 0:
        jobs = min(os.cpu_count() or 1, 12, len(files))

    programs: dict[str, Any] = (
        live_source_programs_out if live_source_programs_out is not None else {})

    total_source_bytes = 0
    for f in files:
        sp = f.get("source_path")
        if isinstance(sp, str):
            try:
                total_source_bytes += os.path.getsize(sp)
            except OSError:
                total_source_bytes += 200_000
    if jobs <= 1 or len(files) <= 1 or (total_source_bytes < 500_000 and (bool(live_models) or len(files) < 8)):
        results = []
        for f in files:
            fid = str(f.get("id", ""))
            bd = live_models.pop(fid, None) if live_models else None
            if bd is None and "source_token_dag" not in f:
                res, prog = _parse_file_pool_worker((f, None, default_inc, default_fc))
                results.append(res)
                if prog is not None:
                    programs[fid] = prog
            else:
                results.append(
                    _parse_file_worker_live(
                        f,
                        live_bundle_dag=bd,
                        live_source_programs_out=programs,
                        include_checkpoint=False,
                    )
                )
    else:
        # Use forkserver so workers never inherit a multi-GB parent heap via CoW
        # and cyclic GC cannot duplicate parent preproc models across all workers.
        # When live_models is empty (deferred preproc), the parent heap holds no
        # preproc models, so single-threaded fork avoids forkserver cold-import
        # overhead and IPC bundle/dag pickling.
        import multiprocessing
        import threading
        use_fork = (
            not live_models
            and threading.active_count() == 1
            and "fork" in multiprocessing.get_all_start_methods()
        )
        start_method = "fork" if use_fork else "forkserver"
        effective_jobs = (
            min(jobs, max(1, (len(files) + 11) // 12))
            if use_fork
            else jobs
        )
        chunksize = max(1, min(32, len(files) // (effective_jobs * 4)))

        def _task_iter() -> Any:
            for f in files:
                fid = str(f.get("id", ""))
                bd = live_models.pop(fid, None) if live_models else None
                yield (f, bd, default_inc, default_fc)

        results = []
        try:
            mp_ctx = multiprocessing.get_context(start_method)
            mtpc = None if use_fork else 64
            with mp_ctx.Pool(processes=effective_jobs, maxtasksperchild=mtpc) as pool:
                for f, (res, prog) in zip(
                    files,
                    pool.imap(_parse_file_pool_worker, _task_iter(), chunksize=chunksize),
                ):
                    results.append(res)
                    if prog is not None:
                        programs[str(f.get("id", ""))] = prog
        except (OSError, EOFError, BrokenPipeError, ValueError):
            # Pool unavailable (e.g. restricted forkserver / low memory) → serial.
            for f in files[len(results):]:
                fid = str(f.get("id", ""))
                bd = live_models.pop(fid, None) if live_models else None
                res, prog = _parse_file_pool_worker((f, bd, default_inc, default_fc))
                results.append(res)
                if prog is not None:
                    programs[fid] = prog
        finally:
            if live_models is not None:
                live_models.clear()

    parse_result = {
        "step": "parse",
        "files": results,
    }
    stash_live_parse(work_dir, parse_result, programs)

    for result in results:
        status = "OK" if result["status"] == "ok" else "FAIL"
        print(f"  [{status}] {result['source_path']}")

    disk_files = [
        {k: v for k, v in r.items()
         if k not in ("source_event_bundle", "source_token_dag", "source_program")}
        if r.get("status") == "ok" else r
        for r in results
    ]
    write_json(work_dir, "parse.json", {"step": "parse", "files": disk_files})

    ok_count = sum(1 for f in results if f["status"] == "ok")
    print(f"Parsed {ok_count}/{len(results)} file(s) successfully")

    return parse_result


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 3: Parse Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()
    run_parse(args.work_dir, args.force)


if __name__ == "__main__":
    main()
