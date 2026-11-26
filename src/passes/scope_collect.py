"""WP2.5 Pass 2: collect program scopes and validate M2 top-level unit restrictions."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from src.hir.associations import CollectedBlockRecord
from src.hir.guards import Proof
from src.hir.semantic_builder import (
    CellKey,
    CollectedEntryRecord,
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
from src.hir.semantic_values import CompilationID, EntityID, EntityKind, FileID, NodeID, ScopeID, ScopeKind
from src.hir.source_model import (
    NoSourceValue,
    SourceChild,
    SourceChoice,
    SourceNode,
    SourceNodeKind,
    SourceProgram,
    SourceSequenceValue,
    SourceToken,
    SourceTypeSelectorKind,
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


def normalize_complex_star_kind(
    var_type: str,
    kind_val: int,
    ks_tok: str,
    ks_fld: object,
) -> tuple[int, str]:
    """Convert total-byte COMPLEX*8/16/32 star specifier to Fortran component kind 4/8/16."""
    if var_type != "COMPLEX":
        return kind_val, ks_tok
    is_star = (
        not isinstance(ks_fld, SourceTypeSelectorSyntax)
        or ks_fld.selector is SourceTypeSelectorKind.STAR_LENGTH
        or any(sl.token.spelling.strip() == "*" for sl in ks_fld.source_slices)
    )
    if not is_star:
        return kind_val, ks_tok
    if kind_val in (8, 16, 32):
        kind_val //= 2
    if ks_tok.isdigit() and int(ks_tok) in (8, 16, 32):
        ks_tok = str(int(ks_tok) // 2)
    return kind_val, ks_tok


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


def _collect_block_scopes(
    builder: SemanticBuilder,
    file_id: FileID,
    enclosing_scope: ScopeID,
    item: object,
) -> None:
    """Recursively register BlockConstruct lexical scopes inside execution bodies."""
    if isinstance(item, SourceChild):
        nid = item.node_id
        if not builder.has_source_node(nid):
            return
        node = builder.source_node(nid)
        tag = node.node_id.structural_path[1] if len(node.node_id.structural_path) > 1 else ""
        if tag == "BlockConstruct":
            blk_scope = ScopeID(
                file_id=file_id,
                parent=enclosing_scope,
                kind=ScopeKind.BLOCK,
                owner_node=nid,
            )
            builder.add_scope(blk_scope)
            cname = source_scalar_str(node, "name", "").strip().lower()
            rec = CollectedBlockRecord(
                block_node_id=nid,
                block_scope=blk_scope,
                parent_scope=enclosing_scope,
                construct_name=cname,
                guard=builder.node_guard(nid),
            )
            builder.add_block(rec)
            builder.associate_node_record(nid, blk_scope)
            from src.hir.source_model import SOURCE_CONSTRUCT_BODY_FIELDS
            for b_fld in SOURCE_CONSTRUCT_BODY_FIELDS["BlockConstruct"]:
                for b_item in source_field(node, b_fld):
                    _collect_block_scopes(builder, file_id, blk_scope, b_item)
            return
        for fld in node.fields:
            for sub in fld.items:
                _collect_block_scopes(builder, file_id, enclosing_scope, sub)
        return
    if isinstance(item, SourceChoice):
        for alt in item.alternatives:
            for sub in alt.items:
                _collect_block_scopes(builder, file_id, enclosing_scope, sub)
        return
    if isinstance(item, SourceUnitBodySyntax):
        for body_item in item.source_order:
            _collect_block_scopes(builder, file_id, enclosing_scope, body_item.child)
        return
    if isinstance(item, SourceSequenceValue):
        for sub in item.items:
            _collect_block_scopes(builder, file_id, enclosing_scope, sub)
        return


def _collect_unit_node(
    builder: SemanticBuilder,
    prog_idx: int,
    file_id: FileID,
    node: SourceNode,
    dc: DiagnosticCollector,
    *,
    parent_scope: ScopeID | None = None,
    is_module_procedure: bool = False,
    is_internal_procedure: bool = False,
    enclosing_module_name: str = "",
) -> CollectedUnitRecord | None:
    unit_tag = node.node_id.structural_path[1] if len(node.node_id.structural_path) > 1 else ""
    if unit_tag not in ("Program", "Subroutine", "Function", "Module", "Submodule", "BlockData"):
        err = builder.mark_unsupported(
            CellKey(node.node_id, "R5", "unit_kind"),
            "R5",
            f"{unit_tag or 'non-program'} unit is not supported",
            node.node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return None

    default_name = f"_f2c_blockdata_{prog_idx}" if unit_tag == "BlockData" else "main"
    raw_unit_name = source_scalar_str(node, "name", default_name).strip() or default_name
    unit_name = raw_unit_name.lower()
    scope_kind = (
        ScopeKind.PROGRAM
        if unit_tag == "Program"
        else ScopeKind.BLOCK_DATA
        if unit_tag == "BlockData"
        else ScopeKind.MODULE
        if unit_tag == "Module"
        else ScopeKind.SUBMODULE
        if unit_tag == "Submodule"
        else ScopeKind.PROCEDURE
    )
    scope_id = ScopeID(
        file_id=file_id,
        parent=parent_scope,
        kind=scope_kind,
        owner_node=node.node_id,
    )
    builder.add_scope(scope_id)

    ancestor_mod = ""
    parent_sub = ""
    if unit_tag == "Submodule":
        ancestor_mod = source_scalar_str(node, "ancestor_module", "").strip().lower()
        parent_sub = source_scalar_str(node, "parent_submodule", "").strip().lower()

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

    is_bind_c = False
    bind_c_name = ""
    is_elemental = False

    entry_records: list[CollectedEntryRecord] = []

    if unit_tag in ("Subroutine", "Function"):
        decl_scope = parent_scope if parent_scope is not None else scope_id
        proc_eid = EntityID(
            kind=EntityKind.PROCEDURE,
            scope=decl_scope,
            declaration_node=node.node_id,
            item_position=0,
        )
        builder.set_entity_name(proc_eid, raw_unit_name)
        is_bind_c = source_scalar_bool(node, "is_bind_c", False)
        bind_c_name = source_scalar_str(node, "bind_c_name").strip()
        is_elemental = source_scalar_bool(node, "is_elemental", False)
        entry_nodes: list[tuple[SourceNode, int]] = []
        for entry_item in source_field(node, "entries"):
            if isinstance(entry_item, SourceChild) and builder.has_source_node(entry_item.node_id):
                enode = builder.source_node(entry_item.node_id)
                entry_nodes.append((enode, source_scalar_int(enode, "body_pos", -1)))
        if not entry_nodes:
            stmts_before = 0
            for b_phase, b_cid in iter_unit_body_nodes(builder, node):
                bnode = builder.source_node(b_cid)
                if (b_phase is SourceUnitBodyPhase.CONTAINED_UNIT
                        and bnode.syntax_class.value == "Subroutine"
                        and source_scalar_bool(bnode, "is_entry", False)):
                    entry_nodes.append((bnode, stmts_before))
                elif b_phase is SourceUnitBodyPhase.EXECUTION:
                    stmts_before += 1
        for e_idx, (enode, e_body_pos) in enumerate(entry_nodes):
            raw_ename = source_scalar_str(enode, "name").strip()
            ename = raw_ename.lower()
            if not ename:
                continue
            entry_eid = EntityID(
                kind=EntityKind.PROCEDURE,
                scope=decl_scope,
                declaration_node=enode.node_id,
                item_position=e_idx + 1,
            )
            builder.set_entity_name(entry_eid, raw_ename)
            e_dummies, _ = source_dummy_arguments(enode)
            e_alt_ret = sum(ia for _, _, ia in e_dummies)
            e_dnames = tuple(rd.lower() for _, rd, ia in e_dummies if not ia)
            e_dnids = tuple(dn for dn, _, ia in e_dummies if not ia)
            e_res_raw = source_scalar_str(enode, "result_name").strip().lower()
            e_res_name = e_res_raw or (ename if unit_tag == "Function" else "")
            entry_records.append(
                CollectedEntryRecord(
                    name=ename,
                    proc_entity_id=entry_eid,
                    node_id=enode.node_id,
                    body_pos=e_body_pos,
                    dummy_names=e_dnames,
                    dummy_node_ids=e_dnids,
                    alt_return_count=e_alt_ret,
                    result_name=e_res_name,
                    guard=builder.node_guard(enode.node_id),
                )
            )
        dummies, has_guarded_dummy = source_dummy_arguments(node)
        alt_return_count = sum(is_alt for _, _, is_alt in dummies)
        if alt_return_count and unit_tag == "Function":
            err = builder.mark_conflict(
                CellKey(node.node_id, "R4", "alt_return"),
                "alternate return dummy is not permitted in a FUNCTION",
                node_id=node.node_id,
            ).error
            dc.error("E_CONFLICT", str(err))
            return None
        if has_guarded_dummy:
            err = builder.mark_unsupported(
                CellKey(node.node_id, "R5", "guarded_dummy"),
                "R5",
                f"guarded dummy parameter list in '{raw_unit_name}' is not supported yet",
                node.node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return None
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
            return None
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
                return None
            from src.hir.semantic_builder import normalize_derived_type_spelling
            pr_type = normalize_derived_type_spelling(source_scalar_str(node, "return_type").strip().upper())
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
            pr_kind, _ = normalize_complex_star_kind(pr_type, pr_kind, "", rks)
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

    rec = CollectedUnitRecord(
        program_index=prog_idx,
        file_id=file_id,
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
        is_bind_c=is_bind_c,
        bind_c_name=bind_c_name,
        is_elemental=is_elemental,
        entries=tuple(entry_records),
        parent_scope=parent_scope,
        enclosing_module_name=enclosing_module_name,
        ancestor_module_name=ancestor_mod,
        parent_submodule_name=parent_sub,
        is_module_procedure=is_module_procedure,
        is_internal_procedure=is_internal_procedure,
    )
    builder.add_unit(rec)
    if proc_eid is not None:
        builder.associate_node_record(node.node_id, proc_eid)

    body_val = source_single_field(node, "unit_body")
    if isinstance(body_val, SourceUnitBodySyntax):
        for body_item in body_val.source_order:
            if body_item.phase is SourceUnitBodyPhase.EXECUTION:
                _collect_block_scopes(builder, file_id, scope_id, body_item.child)

    child_is_mod_proc = unit_tag in ("Module", "Submodule")
    child_mod_name = (
        unit_name if unit_tag == "Module"
        else ancestor_mod if unit_tag == "Submodule"
        else ""
    )
    for phase, child_id in iter_unit_body_nodes(builder, node):
        child_node = builder.source_node(child_id)
        if phase is SourceUnitBodyPhase.CONTAINED_UNIT or (
            phase is SourceUnitBodyPhase.GUARDED and child_node.kind is SourceNodeKind.PROGRAM_UNIT
        ):
            if (child_node.syntax_class.value == "Subroutine"
                    and source_scalar_bool(child_node, "is_entry", False)):
                continue
            if is_internal_procedure:
                err = builder.mark_conflict(
                    CellKey(child_id, "R3", "nested_contains"),
                    f"internal procedure '{raw_unit_name}' cannot contain nested CONTAINS procedures",
                    node_id=child_id,
                ).error
                dc.error("E_CONFLICT", str(err))
                continue
            _collect_unit_node(
                builder,
                prog_idx,
                file_id,
                child_node,
                dc,
                parent_scope=scope_id,
                is_module_procedure=child_is_mod_proc,
                is_internal_procedure=not child_is_mod_proc,
                enclosing_module_name=child_mod_name,
            )
    return rec


class ScopeCollectPass(Pass):
    """Build compilation GuardArena, initialize SemanticBuilder, and collect unit/block scopes."""

    name = "scope-collect"
    description = "Merge source guard domains and collect program/module/procedure/block scopes"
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
        builder.set_external_file_ids(getattr(ctx, "external_module_file_ids", frozenset()))
        builder.register_source_programs(
            programs,
            guard_map,
            file_paths=ctx.source_file_paths,
        )
        ctx.semantic_builder = builder
        arena = builder.guard_arena()
        seen_modules: dict[str, list[CollectedUnitRecord]] = {}

        def _iter_root_children(item: object) -> list[SourceChild]:
            if isinstance(item, SourceChild):
                return [item]
            if isinstance(item, SourceChoice):
                out_c: list[SourceChild] = []
                for alt in item.alternatives:
                    for sub in alt.items:
                        out_c.extend(_iter_root_children(sub))
                return out_c
            if isinstance(item, SourceSequenceValue):
                out_s: list[SourceChild] = []
                for sub_seq in item.items:
                    out_s.extend(_iter_root_children(sub_seq))
                return out_s
            return []

        for prog_idx, prog in enumerate(programs):
            for sf in prog.files:
                for raw_root_item in sf.root_items:
                    root_children = _iter_root_children(raw_root_item)
                    if not root_children and not isinstance(raw_root_item, SourceChoice):
                        dc.error("E_UNSUP", "[R3] branched top-level program unit is out of scope")
                        continue
                    for root_child in root_children:
                        node = builder.source_node(root_child.node_id)
                        if node.kind is not SourceNodeKind.PROGRAM_UNIT:
                            err = builder.mark_unsupported(
                                CellKey(node.node_id, "R5", "unit"),
                                "R5",
                                f"unsupported root node kind {node.kind.value}",
                                node.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        rec = _collect_unit_node(builder, prog_idx, sf.file_id, node, dc)
                        if rec is not None and rec.unit_kind == "Module":
                            g_new = builder.node_guard(rec.unit_node_id)
                            for prev in seen_modules.get(rec.name, ()):
                                g_prev = builder.node_guard(prev.unit_node_id)
                                if arena.satisfiable(arena.and_(g_prev, g_new)) is not Proof.NO:
                                    cerr = builder.mark_conflict(
                                        CellKey(rec.unit_node_id, "R3", "dup_module"),
                                        f"duplicate MODULE '{rec.name}' under overlapping guards",
                                        node_id=rec.unit_node_id,
                                    ).error
                                    dc.error("E_CONFLICT", str(cerr))
                            seen_modules.setdefault(rec.name, []).append(rec)

        ctx.mixed_build = not any(u.unit_kind == "Program" for u in builder.units())
        ctx.scopes_collected = StageToken("scope-collect", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
