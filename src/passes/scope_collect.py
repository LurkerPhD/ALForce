"""WP2.5 Pass 2: collect program scopes and validate M2 top-level unit restrictions."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from src.hir.semantic_builder import (
    CellKey,
    CollectedUnitRecord,
    SemanticBuilder,
    StageToken,
    merge_source_guard_domains,
    source_dummy_arguments,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_values import CompilationID, EntityID, EntityKind, NodeID, ScopeID, ScopeKind
from src.hir.source_model import (
    NoSourceValue,
    SourceChild,
    SourceChoice,
    SourceNode,
    SourceNodeKind,
    SourceProgram,
    SourceSequenceValue,
    SourceToken,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


def _walk_body_children(item: object, out: list[tuple[SourceUnitBodyPhase, NodeID]]) -> None:
    if isinstance(item, SourceUnitBodySyntax):
        for body_item in item.source_order:
            child = body_item.child
            if isinstance(child, SourceChild):
                out.append((body_item.phase, child.node_id))
            elif isinstance(child, SourceChoice):
                for alt in child.alternatives:
                    for sub in alt.items:
                        _walk_body_children((body_item.phase, sub), out)
    elif isinstance(item, tuple) and len(item) == 2:
        phase, sub = item
        if isinstance(sub, SourceChild):
            out.append((phase, sub.node_id))
        elif isinstance(sub, SourceChoice):
            for alt in sub.alternatives:
                for nested in alt.items:
                    _walk_body_children((phase, nested), out)


def iter_unit_body_nodes(
    builder: SemanticBuilder,
    unit_node: SourceNode,
) -> list[tuple[SourceUnitBodyPhase, NodeID]]:
    """Return flattened (phase, child NodeID) pairs in unit body source order."""
    out: list[tuple[SourceUnitBodyPhase, NodeID]] = []
    body = source_single_field(unit_node, "unit_body")
    if isinstance(body, SourceUnitBodySyntax):
        _walk_body_children(body, out)
        return out
    for field_name in ("specification", "execution", "contained_units"):
        phase = (
            SourceUnitBodyPhase.SPECIFICATION
            if field_name == "specification"
            else SourceUnitBodyPhase.EXECUTION
            if field_name == "execution"
            else SourceUnitBodyPhase.CONTAINED_UNIT
        )
        fld_val = source_single_field(unit_node, field_name)
        _walk_body_children((phase, fld_val), out)
    return out


def _compute_compilation_id(
    programs: Sequence[SourceProgram],
    ctx: PassContext,
) -> CompilationID:
    digest_h = hashlib.sha256()
    for prog in programs:
        digest_h.update(repr(prog.source_id.key).encode("utf-8"))
        for sf in prog.files:
            digest_h.update(repr(sf.file_id.key).encode("utf-8"))
    source_digest = digest_h.hexdigest()[:16]
    abi_axis = (ctx.int_width, ctx.real_width, ctx.name_suffix, ctx.fortran_compiler)
    ext_key = (len(programs),)
    sem_h = hashlib.sha256(f"{source_digest}:{abi_axis}:{ext_key}".encode("utf-8"))
    return CompilationID(
        source_digest=source_digest,
        abi_axis_key=abi_axis,
        external_domain_key=ext_key,
        semantic_digest=sem_h.hexdigest()[:16],
    )


class ScopeCollectPass(Pass):
    """Build compilation GuardArena, initialize SemanticBuilder, and collect top-level scopes."""

    name = "scope-collect"
    description = "Merge source guard domains and collect top-level PROGRAM/procedure scopes"
    input_type = dict
    output_type = dict
    requires = {"source_programs", "source_file_paths", "source_validated"}
    produces = {"guard_domain", "semantic_builder", "scopes_collected", "mixed_build"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        programs: list[SourceProgram] = list(ctx.source_programs or [])
        if not programs:
            dc.error("E060", "scope-collect requires at least one decoded SourceProgram")
            return PassResult.failure(dc, partial_output=input_data)

        guard_domain, guard_map = merge_source_guard_domains(programs)
        ctx.guard_domain = guard_domain

        compilation_id = _compute_compilation_id(programs, ctx)
        builder = SemanticBuilder(compilation_id=compilation_id, guard_domain=guard_domain)
        builder.register_source_programs(
            programs,
            guard_map,
            file_paths=ctx.source_file_paths,
        )
        ctx.semantic_builder = builder

        for prog_idx, prog in enumerate(programs):
            for sf in prog.files:
                for root_item in sf.root_items:
                    if not isinstance(root_item, SourceChild):
                        dc.error("E_UNSUP", "[R3] branched top-level program unit is out of scope")
                        continue
                    node = builder.source_node(root_item.node_id)
                    if node.kind is not SourceNodeKind.PROGRAM_UNIT:
                        err = builder.mark_unsupported(
                            CellKey(node.node_id, "R5", "unit"),
                            "R5",
                            f"unsupported root node kind {node.kind.value} in M2",
                            node.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    unit_tag = (
                        node.node_id.structural_path[1]
                        if len(node.node_id.structural_path) > 1
                        else ""
                    )
                    if unit_tag not in ("Program", "Subroutine", "Function"):
                        family = "R6" if unit_tag == "Module" else "R5"
                        err = builder.mark_unsupported(
                            CellKey(node.node_id, family, "unit_kind"),
                            family,
                            f"{unit_tag or 'non-program'} unit is not supported in M6.a",
                            node.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    raw_unit_name = source_scalar_str(node, "name", "main").strip()
                    unit_name = raw_unit_name.lower()
                    scope_kind = (
                        ScopeKind.PROGRAM
                        if unit_tag == "Program"
                        else ScopeKind.PROCEDURE
                    )
                    scope_id = ScopeID(
                        file_id=sf.file_id,
                        parent=None,
                        kind=scope_kind,
                        owner_node=node.node_id,
                    )
                    builder.add_scope(scope_id)

                    proc_eid: EntityID | None = None
                    dummy_names: list[str] = []
                    dummy_node_ids: list[NodeID] = []
                    raw_res = ""
                    has_explicit_res = False
                    res_name = ""
                    pr_type = ""
                    pr_kind = 0
                    pr_kind_name = ""
                    pr_kind_node: NodeID | None = None
                    pr_len = 0
                    pr_len_node: NodeID | None = None
                    pr_len_assumed = False
                    is_pure = False
                    is_recursive = False
                    alt_return_count = 0

                    if unit_tag in ("Subroutine", "Function"):
                        proc_eid = EntityID(
                            kind=EntityKind.PROCEDURE,
                            scope=scope_id,
                            declaration_node=node.node_id,
                            item_position=0,
                        )
                        builder.set_entity_name(proc_eid, raw_unit_name)
                        if source_scalar_bool(node, "is_bind_c", False):
                            err = builder.mark_unsupported(
                                CellKey(node.node_id, "R5", "bind_c"),
                                "R5",
                                f"BIND(C) procedure '{raw_unit_name}' is not supported in M6.a",
                                node.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        if source_scalar_bool(node, "is_elemental", False):
                            err = builder.mark_unsupported(
                                CellKey(node.node_id, "R5", "elemental"),
                                "R5",
                                f"ELEMENTAL procedure '{raw_unit_name}' is not supported in M6.a",
                                node.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        if source_field(node, "entries"):
                            err = builder.mark_unsupported(
                                CellKey(node.node_id, "R5", "entry"),
                                "R5",
                                f"ENTRY inside '{raw_unit_name}' is not supported in M6.a",
                                node.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        dummies, has_guarded_dummy = source_dummy_arguments(node)
                        alt_return_count = sum(is_alt for _, _, is_alt in dummies)
                        if alt_return_count and unit_tag == "Function":
                            err = builder.mark_conflict(
                                CellKey(node.node_id, "R4", "alt_return"),
                                "alternate return dummy is not permitted in a FUNCTION",
                                node_id=node.node_id).error
                            dc.error("E_CONFLICT", str(err))
                            continue
                        if has_guarded_dummy:
                            err = builder.mark_unsupported(
                                CellKey(node.node_id, "R5", "guarded_dummy"),
                                "R5",
                                f"guarded dummy parameter list in '{raw_unit_name}' is not supported in M6.a",
                                node.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        seen_dummies: set[str] = set()
                        dup_dummy = False
                        for d_nid, raw_d, is_alt in dummies:
                            if is_alt:
                                continue
                            low_d = raw_d.lower()
                            if low_d in seen_dummies:
                                cerr = builder.mark_conflict(
                                    CellKey(d_nid, "R4", "dummy"),
                                    f"duplicate dummy argument '{raw_d}' in '{raw_unit_name}'",
                                    subject=proc_eid,
                                    node_id=d_nid,
                                ).error
                                dc.error("E_CONFLICT", str(cerr))
                                dup_dummy = True
                            seen_dummies.add(low_d)
                            dummy_names.append(low_d)
                            dummy_node_ids.append(d_nid)
                        if dup_dummy:
                            continue
                        is_pure = source_scalar_bool(node, "is_pure", False)
                        is_recursive = source_scalar_bool(node, "is_recursive", False)
                        if unit_tag == "Function":
                            raw_res = source_scalar_str(node, "result_name").strip()
                            has_explicit_res = bool(raw_res)
                            res_name = raw_res.lower() if has_explicit_res else unit_name
                            if has_explicit_res and res_name == unit_name:
                                cerr = builder.mark_conflict(
                                    CellKey(node.node_id, "R4", "result"),
                                    f"FUNCTION '{raw_unit_name}' RESULT('{raw_res}') cannot match function name",
                                    subject=proc_eid,
                                    node_id=node.node_id,
                                ).error
                                dc.error("E_CONFLICT", str(cerr))
                                continue
                            pr_type = source_scalar_str(node, "return_type").strip().upper()
                            if re.fullmatch(r"CHARACTER\s*\*\s*\(\s*\*\s*\)", pr_type):
                                pr_type = "CHARACTER"
                                pr_len_assumed = True
                            pr_kind = source_scalar_int(node, "return_kind", 0)
                            rks = source_single_field(node, "return_kind_selector")
                            if isinstance(rks, SourceTypeSelectorSyntax):
                                if isinstance(rks.expression, SourceChild):
                                    pr_kind_node = rks.expression.node_id
                                elif isinstance(rks.expression, SourceToken):
                                    tok_s = rks.expression.spelling.strip()
                                    if tok_s.isdigit():
                                        pr_kind = int(tok_s)
                                    elif tok_s:
                                        pr_kind_name = tok_s.lower()
                            rls = source_single_field(node, "return_length_selector")
                            if isinstance(rls, SourceTypeSelectorSyntax):
                                ls_expr = rls.expression
                                first = (
                                    ls_expr.items[0]
                                    if isinstance(ls_expr, SourceSequenceValue) and ls_expr.items
                                    else ls_expr
                                )
                                if isinstance(first, SourceChild):
                                    pr_len_node = first.node_id
                                elif isinstance(first, SourceToken) and first.spelling.strip().isdigit():
                                    pr_len = int(first.spelling.strip())
                                elif isinstance(first, SourceToken) and first.spelling.strip() == "*":
                                    pr_len_assumed = True
                                elif isinstance(first, NoSourceValue):
                                    pr_len_assumed = any(
                                        sl.token.spelling.strip() == "*"
                                        for sl in rls.source_slices
                                    )

                    builder.add_unit(
                        CollectedUnitRecord(
                            program_index=prog_idx,
                            file_id=sf.file_id,
                            unit_node_id=node.node_id,
                            unit_scope=scope_id,
                            name=unit_name,
                            unit_kind=unit_tag,
                            proc_entity_id=proc_eid,
                            dummy_names=tuple(dummy_names),
                            dummy_node_ids=tuple(dummy_node_ids),
                            result_name=res_name,
                            has_explicit_result_clause=has_explicit_res,
                            prefix_return_type=pr_type,
                            prefix_return_kind=pr_kind,
                            prefix_return_kind_name=pr_kind_name,
                            prefix_return_kind_node=pr_kind_node,
                            prefix_return_len=pr_len,
                            prefix_return_len_node=pr_len_node,
                            prefix_return_len_is_assumed=pr_len_assumed,
                            is_pure=is_pure,
                            is_recursive=is_recursive,
                            alt_return_count=alt_return_count,
                        )
                    )
                    if proc_eid is not None:
                        builder.associate_node_record(node.node_id, proc_eid)
                    for phase, child_id in iter_unit_body_nodes(builder, node):
                        if phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R5", "contained_unit"),
                                "R5",
                                "contained procedures are not supported in M6.a",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))

        ctx.mixed_build = not any(u.unit_kind == "Program" for u in builder.units())
        ctx.scopes_collected = StageToken("scope-collect", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
