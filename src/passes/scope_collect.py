"""WP2.5 Pass 2: collect program scopes and validate M2 top-level unit restrictions."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from src.hir.semantic_builder import (
    CellKey,
    CollectedUnitRecord,
    SemanticBuilder,
    StageToken,
    merge_source_guard_domains,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_values import CompilationID, NodeID, ScopeID, ScopeKind
from src.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceNode,
    SourceNodeKind,
    SourceProgram,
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
    """Build compilation GuardArena, initialize SemanticBuilder, and collect PROGRAM scopes."""

    name = "scope-collect"
    description = "Merge source guard domains and collect top-level PROGRAM scopes"
    input_type = dict
    output_type = dict
    requires = {"source_programs", "source_file_paths", "source_validated"}
    produces = {"guard_domain", "semantic_builder", "scopes_collected"}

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
                    if unit_tag != "Program":
                        family = "R6" if unit_tag == "Module" else "R5"
                        err = builder.mark_unsupported(
                            CellKey(node.node_id, family, "unit_kind"),
                            family,
                            f"{unit_tag or 'non-program'} unit is not supported in M2",
                            node.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    unit_name = source_scalar_str(node, "name", "main").lower()
                    scope_id = ScopeID(
                        file_id=sf.file_id,
                        parent=None,
                        kind=ScopeKind.PROGRAM,
                        owner_node=node.node_id,
                    )
                    builder.add_scope(scope_id)
                    builder.add_unit(
                        CollectedUnitRecord(
                            program_index=prog_idx,
                            file_id=sf.file_id,
                            unit_node_id=node.node_id,
                            unit_scope=scope_id,
                            name=unit_name,
                        )
                    )
                    for phase, child_id in iter_unit_body_nodes(builder, node):
                        if phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R5", "contained_unit"),
                                "R5",
                                "contained procedures are not supported in M2",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))

        ctx.scopes_collected = StageToken("scope-collect", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
