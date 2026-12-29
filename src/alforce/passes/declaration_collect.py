"""WP2.5 Pass 3: collect explicit declarations and reject unsupported M2 declaration forms."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
import re
from typing import Any, cast

from alforce.hir.associations import (
    CollectedAccessibilityRecord,
    CollectedImportRecord,
    CollectedUseRecord,
)
from alforce.hir.guards import Proof, evaluate_guard_in_build
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedCommonBlockRecord,
    CollectedCrayPointerRecord,
    CollectedDataStmtRecord,
    CollectedDeclArm,
    CollectedEquivalenceGroupRecord,
    CollectedEquivalenceItem,
    CollectedFormatRecord,
    CollectedImplicitRule,
    CollectedNamelistRecord,
    CollectedSaveStmtRecord,
    CollectedStmtFuncRecord,
    SemanticBuilder,
    SourceDimSpec,
    is_assignment_shaped_data_stmt,
    normalize_derived_type_spelling,
    source_char_len_selector_arms,
    source_decl_dimension_arms,
    source_array_subscripts,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_subtree_has_macro_operand,
)
from alforce.hir.semantic_values import EntityID, EntityKind, FileID, GuardID, NodeID, ScopeID, ScopeKind
from alforce.hir.source_model import (
    GuardedExpressionActual,
    NoSourceValue,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingEntry,
    SourceMappingValue,
    MacroExpansionArmID,
    SourceMacroDefineEvent,
    SourceMacroUndefEvent,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceToken,
    SourceTypeSelectorSyntax,
    iter_source_nested_stmt_ids,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
    flags_for_file,
)
from alforce.passes.scope_collect import (
    iter_unit_body_nodes,
    normalize_complex_star_kind,
)


from alforce.passes._decl_collect_helpers import (
    _EVENT_INDEX_CACHE,
    _LINE_TOKENS_CACHE,
    _SUPPORTED_ATTRS,
    _SUPPORTED_DECL_TYPES,
    _classify_decl_attrs,
    _collect_derived_type,
    _collect_interface_block,
    _event_tokens_for_span,
    _extract_attributes,
    _extract_rename_pairs,
    _extract_str_list,
    _get_file_line_tokens,
    _get_stripped_line_tokens,
    _is_supported_decl_type,
    _iter_block_body_node_ids,
    _recover_generic_specs_from_tokens,
    _resolve_decl_dimension_arms,
    _unsupported_family_for_attr,
    _unsupported_family_for_type,
    _validate_decl_dims,
)

__all__ = [
    "DeclarationCollectPass",
    "_EVENT_INDEX_CACHE",
    "_LINE_TOKENS_CACHE",
    "_event_tokens_for_span",
]


def _iter_expression_choices(
    builder: SemanticBuilder, node_id: NodeID,
) -> list[SourceChoice]:
    """Return the guarded choices nested inside *node_id*'s expression subtree."""
    choices: list[SourceChoice] = []
    seen_nodes: set[NodeID] = set()
    seen_choices: set[int] = set()
    stack: list[object] = [SourceChild(node_id)]
    while stack:
        item = stack.pop()
        if isinstance(item, SourceChild):
            if item.node_id in seen_nodes or not builder.has_source_node(item.node_id):
                continue
            seen_nodes.add(item.node_id)
            node = builder.source_node(item.node_id)
            for fld in node.fields:
                stack.extend(fld.items)
        elif isinstance(item, SourceChoice):
            if id(item) in seen_choices:
                continue
            seen_choices.add(id(item))
            choices.append(item)
            for alt in item.alternatives:
                stack.extend(alt.items)
        elif isinstance(item, SourceSequenceValue):
            stack.extend(item.items)
        elif isinstance(item, SourceMappingValue):
            stack.extend(entry.value for entry in item.entries)
        elif isinstance(item, SourceActual):
            stack.append(item.value)
        elif isinstance(item, GuardedExpressionActual):
            stack.append(item.choice)
        elif isinstance(item, SourceFieldValueChoice):
            stack.extend(val_alt.value for val_alt in item.alternatives)
        elif hasattr(item, "choice") and isinstance(getattr(item, "choice"), SourceChoice):
            stack.append(getattr(item, "choice"))
        elif hasattr(item, "expression_node") and isinstance(getattr(item, "expression_node"), NodeID):
            stack.append(SourceChild(getattr(item, "expression_node")))
    return choices


def _nested_macro_choice_arms(
    builder: SemanticBuilder, node_id: NodeID,
) -> list[tuple[GuardID, NodeID, str, bool, "MacroExpansionArmID | None"]]:
    """Split an initializer holding nested macro-expansion choices into arms.

    Each macro-expansion choice inside the expression (for example the two
    operand references in ``(M + M)``) is consumed by the parser in place,
    so the initializer stays one expression node whose operand fields carry
    the ``SourceChoice``.  The build-dependent side of every such choice is
    spelled by the macro name, while its sibling arm is the source text.  A
    declaration arm is one live combination of those arm guards; evaluating
    the same initializer node under that guard selects exactly the arm's
    operands.  Returns an empty list when the subtree holds no macro-expansion
    choice (the initializer is unconditional).
    """
    arena = builder.guard_arena()
    choices = [
        choice for choice in _iter_expression_choices(builder, node_id)
        if choice.alternatives and any(
            isinstance(alt.arm_id, MacroExpansionArmID)
            for alt in choice.alternatives)
    ]
    if not choices:
        return []
    options: list[list[tuple[GuardID, "MacroExpansionArmID | None", str]]] = []
    for choice in choices:
        choice_options: list[tuple[GuardID, MacroExpansionArmID | None, str]] = []
        for alt in choice.alternatives:
            child_ids = [it.node_id for it in alt.items if isinstance(it, SourceChild)]
            if not child_ids:
                continue
            arm_guard = builder.node_guard(child_ids[0])
            for cid in child_ids[1:]:
                arm_guard = arena.and_(arm_guard, builder.node_guard(cid))
            arm_id = alt.arm_id if isinstance(alt.arm_id, MacroExpansionArmID) else None
            choice_options.append((arm_guard, arm_id, arm_id.macro_name if arm_id is not None else ""))
        if not choice_options:
            return []
        options.append(choice_options)

    combos: list[list[tuple[GuardID, MacroExpansionArmID | None, str]]] = [[]]
    for choice_options in options:
        nxt: list[list[tuple[GuardID, MacroExpansionArmID | None, str]]] = []
        for combo in combos:
            for option in choice_options:
                merged: list[tuple[GuardID, MacroExpansionArmID | None, str]] = [*combo, option]
                guard = option[0]
                for prev in combo:
                    guard = arena.and_(guard, prev[0])
                if arena.satisfiable(guard) is Proof.NO:
                    continue
                nxt.append(merged)
        combos = nxt
        if not combos:
            return []
    arms: list[tuple[GuardID, NodeID, str, bool, MacroExpansionArmID | None]] = []
    for combo in combos:
        guard = combo[0][0]
        for _g, _aid, _mn in combo[1:]:
            guard = arena.and_(guard, _g)
        names = {mn for _g, _aid, mn in combo if mn}
        macro_name = next(iter(names)) if len(names) == 1 else ""
        external = bool(macro_name) and source_subtree_has_macro_operand(
            builder, node_id, active_guard=guard)
        arm_id = next((aid for _g, aid, _mn in combo if aid is not None), None)
        arms.append((guard, node_id, macro_name, external, arm_id))
    return arms


def _macro_initializer_arms(
    builder: SemanticBuilder, init_val: object,
) -> list[tuple[GuardID | None, NodeID | None, str, bool, "MacroExpansionArmID | None"]]:
    """Split a PARAMETER initializer into its guarded source arms.

    A plain ``SourceChild`` initializer is one unconditional arm, unless its
    expression subtree carries nested macro-expansion choices (an operand
    reference the parser consumed in place); those choices partition the
    initializer into a build-supplied arm and its source-spelled sibling.  A
    top-level ``SourceChoice`` initializer (a macro whose expansion differs
    per guard) yields one arm per alternative, each carrying its *remapped*
    node guard, the macro name that produced the choice, whether the arm is
    the externally-supplied side (its subtree still spells the macro name),
    and the producing ``MacroExpansionArmID`` (or ``None``).
    """
    if isinstance(init_val, SourceChild):
        nested_arms: list[
            tuple[GuardID | None, NodeID | None, str, bool, MacroExpansionArmID | None]
        ] = list(_nested_macro_choice_arms(builder, init_val.node_id))
        if nested_arms:
            return nested_arms
        return [(None, init_val.node_id, "", False, None)]
    if isinstance(init_val, SourceChoice):
        arms: list[tuple[GuardID | None, NodeID | None, str, bool, MacroExpansionArmID | None]] = []
        for alt in init_val.alternatives:
            child = next((it for it in alt.items if isinstance(it, SourceChild)), None)
            if child is None:
                continue
            macro_name = (
                alt.arm_id.macro_name
                if isinstance(alt.arm_id, MacroExpansionArmID) else ""
            )
            child_guard = builder.node_guard(child.node_id)
            external = bool(macro_name) and source_subtree_has_macro_operand(
                builder, child.node_id, active_guard=child_guard)
            # The child node already carries the authoritatively remapped arm
            # guard (registration remapped its source guard).
            arm_id = alt.arm_id if isinstance(alt.arm_id, MacroExpansionArmID) else None
            arms.append((child_guard, child.node_id, macro_name, external, arm_id))
        return arms
    return []


def _register_macro_parameter_group(
    builder: SemanticBuilder,
    arm_ids: list[MacroExpansionArmID],
    arm_guards: list[GuardID],
    arm_external: list[bool],
    macro_name: str,
) -> None:
    """Register a two-way macro-expansion initializer choice as a conditional group.

    The generated C++ tests the macro by whether the build supplied it
    (``#ifdef NAME``), so the synthesized group can represent exactly two
    arms: one externally-supplied side and one source side.  Any other shape
    (a three-way choice such as ``#if !defined M`` wrapping an inner
    ``#if defined C / #define M 1 / #else / #define M 0 / #endif`` -- the
    ppf.h idiom) has more than one source side, which one ``#else`` arm cannot
    stand for: emitting it would produce an invalid ``#else`` after ``#else``.
    Such a choice is left to ``bound_guards``, which emits the source
    ``#if``/``#elif``/``#else`` group the initializer's guard already belongs
    to.
    """
    if not macro_name or len(arm_ids) != 2:
        return
    if sum(1 for external in arm_external if external) != 1:
        return
    # The ``#ifdef`` arm must be registered first: the group's arm list is
    # emitted in registration order, and an ``#else`` preceding its ``#if``
    # is not valid C++.  The externally-supplied side is the ``#ifdef`` arm.
    order = sorted(range(len(arm_ids)), key=lambda i: not arm_external[i])
    for i in order:
        directive = f"#ifdef {macro_name}" if arm_external[i] else "#else"
        builder.register_macro_conditional_group(
            cast(Any, arm_ids[i]), arm_guards[i], directive,
            arm_ids[i].invocation_origin,
        )


class DeclarationCollectPass(Pass):
    """Collect IMPLICIT NONE, scalar declarations, and PARAMETER declarations."""

    name = "declaration-collect"
    description = "Collect explicit declarations from M2 PROGRAM units"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "scopes_collected", "source_file_flag_ids"}
    produces = {"declarations_collected"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "declaration-collect missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        entity_counter: dict[tuple[object, str], tuple[EntityID, str]] = {}

        # Per-file build macro environment for dead-branch COMMON pruning.
        file_flag_ids = getattr(ctx, "source_file_flag_ids", None) or {}
        file_path_map = dict(builder.file_paths())
        file_defined_macros_map: dict[FileID, set[str]] = {}
        for sp_prog in builder.source_programs():
            for sf in sp_prog.files:
                defs = file_defined_macros_map.setdefault(sf.file_id, set())
                for ev in sf.events:
                    if isinstance(ev.payload, (SourceMacroDefineEvent, SourceMacroUndefEvent)):
                        defs.add(ev.payload.name)
        file_active_macros_cache: dict[FileID, tuple[dict[str, str | None], frozenset[str]]] = {}

        def _build_macros_for_file(fid: FileID) -> tuple[dict[str, str | None], frozenset[str]]:
            cached = file_active_macros_cache.get(fid)
            if cached is not None:
                return cached
            ff = flags_for_file(ctx, file_flag_ids.get(fid, ""), file_path_map.get(fid, ""))
            comp = (ff.compiler or getattr(ctx, "fortran_compiler", "gfortran") or "gfortran").lower()
            if "ifort" in comp or "ifx" in comp:
                active: dict[str, str | None] = {"F2C_COMPILER_IFORT": "1", "__INTEL_COMPILER": "1"}
            else:
                active = {"F2C_COMPILER_GFORTRAN": "1", "__GFORTRAN__": "1"}
            for d_flag in ff.defines:
                if d_flag.startswith("-D"):
                    body = d_flag[2:]
                    if "=" in body:
                        mname, mval = body.split("=", 1)
                        active[mname.strip()] = mval.strip()
                    else:
                        active[body.strip()] = None
                elif d_flag.startswith("-U"):
                    active.pop(d_flag[2:].strip(), None)
            res_m = (active, frozenset(file_defined_macros_map.get(fid, ())))
            file_active_macros_cache[fid] = res_m
            return res_m

        arena_dc = builder.guard_arena()
        all_units_dc = builder.units()
        contained_guards_by_parent: dict[ScopeID | None, dict[str, Any]] = {}
        mod_scope_by_name_sf: dict[str, ScopeID] = {}
        for _u_dc in all_units_dc:
            cg_map = contained_guards_by_parent.setdefault(_u_dc.parent_scope, {})
            ug_dc = builder.node_guard(_u_dc.unit_node_id)
            cg_map[_u_dc.name] = arena_dc.or_(cg_map[_u_dc.name], ug_dc) if _u_dc.name in cg_map else ug_dc
            if _u_dc.unit_kind == "Module":
                mod_scope_by_name_sf[_u_dc.name] = _u_dc.unit_scope

        for unit in all_units_dc:
            unit_node = builder.source_node(unit.unit_node_id)
            dummy_set = frozenset(unit.dummy_names) | frozenset(
                dn for e in unit.entries for dn in e.dummy_names
            )
            cray_pointee_names: set[str] = set()
            for _ph_cp, _cid_cp in iter_unit_body_nodes(builder, unit_node):
                _cn_cp = builder.source_node(_cid_cp)
                _tg_cp = _cn_cp.node_id.structural_path[1] if len(_cn_cp.node_id.structural_path) > 1 else ""
                if _tg_cp == "PointerStmt" and _cn_cp.fields:
                    for _it_cp in _cn_cp.fields[0].items:
                        if isinstance(_it_cp, SourceMappingValue):
                            for _e_cp in _it_cp.entries:
                                if _e_cp.key == "pointee" and isinstance(_e_cp.value, SourceScalarValue) and isinstance(_e_cp.value.value, str):
                                    _pn_cp = _e_cp.value.value.strip().lower()
                                    if _pn_cp:
                                        cray_pointee_names.add(_pn_cp)
            cray_pointee_set = frozenset(cray_pointee_names)
            seen_header_char_decl = False
            if unit.unit_kind == "Function" and unit.prefix_return_type:
                norm_pr_type = normalize_derived_type_spelling(unit.prefix_return_type)
                if not _is_supported_decl_type(norm_pr_type):
                    family = _unsupported_family_for_type(unit.prefix_return_type)
                    err = builder.mark_unsupported(
                        CellKey(unit.unit_node_id, family, "return_type"),
                        family,
                        f"function return type '{unit.prefix_return_type}' is not supported",
                        unit.unit_node_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                else:
                    res_eid = EntityID(
                        kind=EntityKind.DATA,
                        scope=unit.unit_scope,
                        declaration_node=unit.unit_node_id,
                        item_position=0,
                    )
                    entity_counter[(unit.unit_scope, unit.result_name)] = (
                        res_eid,
                        unit.result_name,
                    )
                    builder.set_entity_name(res_eid, unit.result_name)
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=res_eid,
                            scope_id=unit.unit_scope,
                            var_name=unit.result_name,
                            guard=builder.node_guard(unit.unit_node_id),
                            var_type=unit.prefix_return_type,
                            kind_value=unit.prefix_return_kind,
                            kind_name=unit.prefix_return_kind_name,
                            kind_selector_node=unit.prefix_return_kind_node,
                            kind_selector_token="",
                            char_len_value=unit.prefix_return_len if unit.prefix_return_len > 0 else 0,
                            char_len_is_assumed=unit.prefix_return_len_is_assumed,
                            char_len_expr_node=unit.prefix_return_len_node,
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=unit.unit_node_id,
                            origin=unit_node.origin,
                            is_from_function_header=True,
                        )
                    )
            def _collect_node_decl(child_id: NodeID, target_scope: ScopeID) -> None:
                nonlocal seen_header_char_decl
                child = builder.source_node(child_id)
                if child.kind is SourceNodeKind.USE_STATEMENT:
                    builder.add_use_record(
                        CollectedUseRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            module_name=source_scalar_str(child, "module_name").strip().lower(),
                            module_nature=source_scalar_str(child, "module_nature").strip().upper(),
                            only_flag=source_scalar_bool(child, "only_flag", False),
                            rename_pairs=_extract_rename_pairs(child),
                            guard=builder.node_guard(child_id),
                        )
                    )
                    return
                tag = child.node_id.structural_path[1] if len(child.node_id.structural_path) > 1 else ""
                if tag in ("TypeDeclaration", "StructureDeclaration"):
                    _collect_derived_type(builder, child, target_scope, dc)
                    return
                if child.kind is SourceNodeKind.INTERFACE_BLOCK or tag == "InterfaceBlock":
                    _collect_interface_block(builder, child, target_scope)
                    return
                if tag == "Format":
                    fmt_lbl = source_scalar_int(child, "label", 0)
                    fmt_str = source_scalar_str(child, "format_string")
                    if fmt_lbl > 0:
                        fmt_fid = child.origin.file_id
                        fmt_sline = child.origin.source_span.start_line
                        def _is_q(s: str) -> bool:
                            return len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0]
                        sorted_fmt_lines, fmt_line_toks = _get_file_line_tokens(builder, fmt_fid)
                        raw_paren_toks: list[str] = []
                        in_fmt_paren = False
                        paren_depth = 0
                        start_idx_f = bisect_left(sorted_fmt_lines, fmt_sline)
                        for ln_p in sorted_fmt_lines[start_idx_f:]:
                            ltoks_p = [
                                t_p for t_p in fmt_line_toks[ln_p]
                                if t_p.spelling.strip() and not t_p.spelling.strip().startswith("!")
                            ]
                            if not ltoks_p:
                                continue
                            if ln_p > fmt_sline:
                                t0 = ltoks_p[0]
                                if t0.spelling.strip() == "&" or (
                                    len(t0.spelling.strip()) == 1 and t0.origin.source_span.start_column == 6
                                ):
                                    ltoks_p = ltoks_p[1:]
                            if ltoks_p and ltoks_p[-1].spelling.strip() == "&":
                                ltoks_p = ltoks_p[:-1]
                            for t_p in ltoks_p:
                                ts_p = t_p.spelling.strip()
                                if not in_fmt_paren:
                                    if ts_p == "(":
                                        in_fmt_paren = True
                                        paren_depth = 1
                                        raw_paren_toks.append(ts_p)
                                else:
                                    raw_paren_toks.append(ts_p)
                                    if ts_p == "(":
                                        paren_depth += 1
                                    elif ts_p == ")":
                                        paren_depth -= 1
                                        if paren_depth == 0:
                                            break
                            if in_fmt_paren and paren_depth == 0:
                                break
                        if raw_paren_toks and any(
                            _is_q(raw_paren_toks[idx_f]) and _is_q(raw_paren_toks[idx_f + 1])
                            for idx_f in range(len(raw_paren_toks) - 1)
                        ):
                            rebuilt_parts: list[str] = []
                            for idx_f, tok_f in enumerate(raw_paren_toks):
                                if idx_f > 0 and _is_q(raw_paren_toks[idx_f - 1]) and _is_q(tok_f):
                                    rebuilt_parts.append(" ")
                                elif (
                                    idx_f > 0
                                    and raw_paren_toks[idx_f - 1][-1].isalnum()
                                    and tok_f[0].isalnum()
                                ):
                                    rebuilt_parts.append(" ")
                                rebuilt_parts.append(tok_f)
                            fmt_str = "".join(rebuilt_parts)
                        builder.add_format_record(
                            CollectedFormatRecord(
                                scope_id=target_scope,
                                node_id=child_id,
                                label=fmt_lbl,
                                format_string=fmt_str,
                                guard=builder.node_guard(child_id),
                                origin=child.origin,
                            )
                        )
                    return
                if tag == "DataStmt":
                    if is_assignment_shaped_data_stmt(child):
                        return
                    builder.add_data_stmt_record(
                        CollectedDataStmtRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            guard=builder.node_guard(child_id),
                            origin=child.origin,
                        )
                    )
                    return
                if tag == "Equivalence":
                    eq_guard = builder.node_guard(child_id)
                    for g_ord, grp in enumerate(source_field(child, "groups")):
                        if not isinstance(grp, SourceSequenceValue):
                            continue
                        eq_items: list[CollectedEquivalenceItem] = []
                        for item in grp.items:
                            if not isinstance(item, SourceMappingValue):
                                continue
                            entries = {e.key: e.value for e in item.entries}
                            name_v = entries.get("name")
                            if not isinstance(name_v, SourceScalarValue) or not isinstance(name_v.value, str):
                                continue
                            vname = name_v.value.strip().lower()
                            if not vname:
                                continue
                            idx_vals: list[int | NodeID] = []
                            idx_v = entries.get("indices")
                            if isinstance(idx_v, SourceSequenceValue):
                                for sub in idx_v.items:
                                    if isinstance(sub, SourceScalarValue) and isinstance(sub.value, int):
                                        idx_vals.append(int(sub.value))
                                    elif isinstance(sub, SourceChild):
                                        idx_vals.append(sub.node_id)
                            sub_s: int | NodeID | None = None
                            sub_e: int | NodeID | None = None
                            ss_v = entries.get("substr_start")
                            if isinstance(ss_v, SourceScalarValue) and isinstance(ss_v.value, int):
                                sub_s = int(ss_v.value)
                            elif isinstance(ss_v, SourceChild):
                                sub_s = ss_v.node_id
                            se_v = entries.get("substr_end")
                            if isinstance(se_v, SourceScalarValue) and isinstance(se_v.value, int):
                                sub_e = int(se_v.value)
                            elif isinstance(se_v, SourceChild):
                                sub_e = se_v.node_id
                            eq_items.append(
                                CollectedEquivalenceItem(
                                    var_name=vname,
                                    index_values=tuple(idx_vals),
                                    substr_start=sub_s,
                                    substr_end=sub_e,
                                )
                            )
                        if len(eq_items) >= 2:
                            builder.add_equivalence_group(
                                CollectedEquivalenceGroupRecord(
                                    scope_id=target_scope,
                                    node_id=child_id,
                                    group_ordinal=g_ord,
                                    items=tuple(eq_items),
                                    guard=eq_guard,
                                    origin=child.origin,
                                )
                            )
                    return
                if tag == "PointerStmt":
                    ptr_guard = builder.node_guard(child_id)
                    for pos, item in enumerate(child.fields[0].items if child.fields else ()):
                        if not isinstance(item, SourceMappingValue):
                            continue
                        entries = {e.key: e.value for e in item.entries}
                        ptr_v = entries.get("pointer")
                        ptee_v = entries.get("pointee")
                        if (
                            not isinstance(ptr_v, SourceScalarValue)
                            or not isinstance(ptr_v.value, str)
                            or not isinstance(ptee_v, SourceScalarValue)
                            or not isinstance(ptee_v.value, str)
                        ):
                            continue
                        raw_ptr = ptr_v.value.strip()
                        raw_ptee = ptee_v.value.strip()
                        ptr_name = raw_ptr.lower()
                        ptee_name = raw_ptee.lower()
                        if not ptr_name or not ptee_name:
                            continue
                        dim_specs_list: list[SourceDimSpec] = []
                        dims_v = entries.get("dims")
                        if isinstance(dims_v, SourceSequenceValue):
                            for d_item in dims_v.items:
                                if isinstance(d_item, SourceSequenceValue):
                                    bounds = d_item.items
                                elif isinstance(d_item, (SourceScalarValue, SourceChild)):
                                    bounds = (d_item,)
                                else:
                                    continue
                                if not bounds:
                                    continue
                                if len(bounds) == 1:
                                    b0 = bounds[0]
                                    if isinstance(b0, SourceScalarValue) and b0.value == "*":
                                        dim_specs_list.append(
                                            SourceDimSpec(lower_scalar=1, upper_scalar="*", form_hint="assumed_size")
                                        )
                                    elif isinstance(b0, SourceScalarValue) and isinstance(b0.value, int):
                                        dim_specs_list.append(
                                            SourceDimSpec(lower_scalar=1, upper_scalar=int(b0.value), form_hint="explicit")
                                        )
                                    elif isinstance(b0, SourceChild):
                                        dim_specs_list.append(
                                            SourceDimSpec(lower_scalar=1, upper_node=b0.node_id, form_hint="explicit")
                                        )
                                elif len(bounds) >= 2:
                                    blo, bhi = bounds[0], bounds[-1]
                                    lo_n = blo.node_id if isinstance(blo, SourceChild) else None
                                    lo_s = blo.value if isinstance(blo, SourceScalarValue) and isinstance(blo.value, (int, str)) else None
                                    hi_n = bhi.node_id if isinstance(bhi, SourceChild) else None
                                    hi_s = bhi.value if isinstance(bhi, SourceScalarValue) and isinstance(bhi.value, (int, str)) else None
                                    f_hint = "assumed_size" if hi_s == "*" else "explicit"
                                    dim_specs_list.append(
                                        SourceDimSpec(
                                            lower_node=lo_n,
                                            upper_node=hi_n,
                                            lower_scalar=lo_s,
                                            upper_scalar=hi_s,
                                            form_hint=f_hint,
                                        )
                                    )
                        dim_specs = tuple(dim_specs_list)
                        builder.add_cray_pointer(
                            CollectedCrayPointerRecord(
                                scope_id=target_scope,
                                node_id=child_id,
                                pointer_name=ptr_name,
                                pointee_name=ptee_name,
                                dim_specs=dim_specs,
                                guard=ptr_guard,
                                origin=child.origin,
                            )
                        )
                        ptr_key = (target_scope, ptr_name)
                        if ptr_key not in entity_counter:
                            ptr_eid = EntityID(
                                kind=EntityKind.DATA,
                                scope=target_scope,
                                declaration_node=child_id,
                                item_position=pos * 2,
                            )
                            entity_counter[ptr_key] = (ptr_eid, raw_ptr)
                            builder.set_entity_name(ptr_eid, raw_ptr)
                            builder.add_decl_arm(
                                CollectedDeclArm(
                                    entity_id=ptr_eid,
                                    scope_id=target_scope,
                                    var_name=ptr_name,
                                    guard=ptr_guard,
                                    var_type="",
                                    kind_value=0,
                                    kind_name="",
                                    kind_selector_node=None,
                                    kind_selector_token="",
                                    is_parameter=False,
                                    initializer_node=None,
                                    decl_node_id=child_id,
                                    origin=child.origin,
                                    is_attr_only=True,
                                )
                            )
                        if dim_specs:
                            key = (target_scope, ptee_name)
                            if key in entity_counter:
                                ptee_eid, _preferred = entity_counter[key]
                            else:
                                ptee_eid = EntityID(
                                    kind=EntityKind.DATA,
                                    scope=target_scope,
                                    declaration_node=child_id,
                                    item_position=pos * 2 + 1,
                                )
                                entity_counter[key] = (ptee_eid, raw_ptee)
                                builder.set_entity_name(ptee_eid, raw_ptee)
                            builder.add_decl_arm(
                                CollectedDeclArm(
                                    entity_id=ptee_eid,
                                    scope_id=target_scope,
                                    var_name=ptee_name,
                                    guard=ptr_guard,
                                    var_type="DIMENSION",
                                    kind_value=0,
                                    kind_name="",
                                    kind_selector_node=None,
                                    kind_selector_token="",
                                    is_parameter=False,
                                    initializer_node=None,
                                    decl_node_id=child_id,
                                    origin=child.origin,
                                    dim_specs=dim_specs,
                                )
                            )
                            builder.associate_node_record(child_id, ptee_eid)
                    return
                if child.kind is not SourceNodeKind.DECLARATION:
                    return
                tag = child.node_id.structural_path[1] if len(child.node_id.structural_path) > 1 else ""
                if tag == "AccessibilityStmt":
                    acc_names = list(_extract_str_list(child, "names"))
                    acc_lower = {n.lower() for n in acc_names}
                    from alforce.passes.scope_collect import _collect_logical_statements_for_origin
                    acc_stmts = _collect_logical_statements_for_origin(
                        builder,
                        child.origin.file_id,
                        builder.node_guard(child.node_id),
                        child.origin.source_span.start_line,
                        child.origin.source_span.start_line + 12,
                    )
                    acc_toks = acc_stmts[0] if acc_stmts else _event_tokens_for_span(builder, child.origin)
                    for gspec in _recover_generic_specs_from_tokens(acc_toks):
                        if gspec not in acc_lower:
                            acc_names.append(gspec)
                            acc_lower.add(gspec)
                    builder.add_accessibility_record(
                        CollectedAccessibilityRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            access=source_scalar_str(child, "access").strip().upper(),
                            names=tuple(acc_names),
                            guard=builder.node_guard(child_id),
                        )
                    )
                    return
                if tag == "ImportStmt":
                    builder.add_import_record(
                        CollectedImportRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            mode=source_scalar_str(child, "mode", "ALL").strip().upper(),
                            names=_extract_str_list(child, "names"),
                            guard=builder.node_guard(child_id),
                        )
                    )
                    return

                var_type = normalize_derived_type_spelling(
                    source_scalar_str(child, "var_type").strip().upper()
                )
                if source_scalar_bool(child, "is_polymorphic", False) and var_type.startswith("TYPE("):
                    var_type = "CLASS(" + var_type[5:]
                decl_guard = builder.node_guard(child_id)

                if var_type == "IMPLICIT":
                    rules = source_single_field(child, "implicit_rules")
                    if isinstance(rules, SourceMappingValue) and not rules.entries:
                        builder.set_implicit_none(target_scope, decl_guard)
                    elif isinstance(rules, SourceMappingValue):
                        for entry in rules.entries:
                            if not isinstance(entry, SourceMappingEntry):
                                continue
                            letter = str(entry.key).strip().lower()
                            val = entry.value
                            if not isinstance(val, SourceSequenceValue) or not val.items:
                                continue
                            items = val.items
                            r_type = (
                                str(items[0].value).strip().upper()
                                if isinstance(items[0], SourceScalarValue)
                                else ""
                            )
                            if r_type not in _SUPPORTED_DECL_TYPES:
                                family = "R3" if r_type in ("TYPE", "CLASS") else "R2"
                                err = builder.mark_unsupported(
                                    CellKey(child_id, family, "implicit_rules"),
                                    family,
                                    f"unsupported IMPLICIT type '{r_type}'",
                                    child_id,
                                ).error
                                dc.error("E_UNSUP", str(err))
                                continue
                            k_or_l = 0
                            if len(items) >= 2 and isinstance(items[1], SourceScalarValue):
                                raw_kl = items[1].value
                                if isinstance(raw_kl, int) and not isinstance(raw_kl, bool):
                                    k_or_l = raw_kl
                            len_name = ""
                            len_inq = False
                            len_expr_node: NodeID | None = None
                            kind_name = ""
                            kind_expr_node: NodeID | None = None
                            selector_spec = (
                                items[2]
                                if len(items) >= 3 and isinstance(items[2], SourceMappingValue)
                                else None
                            )
                            if selector_spec is not None:
                                # CHARACTER rules use the selector as the
                                # length spec; every other type uses it as
                                # the kind spec.
                                for sub_entry in selector_spec.entries:
                                    if sub_entry.key == "name" and isinstance(sub_entry.value, SourceScalarValue):
                                        sel_name = str(sub_entry.value.value).strip().lower()
                                        if r_type == "CHARACTER":
                                            len_name = sel_name
                                        else:
                                            kind_name = sel_name
                                    elif sub_entry.key == "inquiry" and isinstance(sub_entry.value, SourceScalarValue):
                                        if r_type == "CHARACTER":
                                            len_inq = bool(sub_entry.value.value)
                                    elif sub_entry.key == "expr" and isinstance(sub_entry.value, SourceChild):
                                        if r_type == "CHARACTER":
                                            len_expr_node = sub_entry.value.node_id
                                        else:
                                            kind_expr_node = sub_entry.value.node_id
                            if r_type == "CHARACTER" and k_or_l == -1 and not len_name:
                                pass
                            builder.add_implicit_rule(
                                CollectedImplicitRule(
                                    scope_id=target_scope,
                                    letter=letter,
                                    guard=decl_guard,
                                    var_type=r_type,
                                    kind_or_len=k_or_l,
                                    length_name=len_name,
                                    length_inquiry=len_inq,
                                    length_expr_node=len_expr_node,
                                    kind_name=kind_name,
                                    kind_expr_node=kind_expr_node,
                                    origin=child.origin,
                                )
                            )
                    else:
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R2", "implicit_rules"),
                            "R2",
                            "unsupported IMPLICIT statement payload",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                    return

                if var_type == "PARAMETER":
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R2", f"var_{pos}"),
                                "R2",
                                "split declarator list choice requires normalization before M2 collection",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        dim_arms = _resolve_decl_dimension_arms(builder, var_node, child)
                        if any(
                            not _validate_decl_dims(
                                builder,
                                dspecs,
                                var_item.node_id,
                                raw_name,
                                dc,
                                is_dummy=var_name in dummy_set,
                            )
                            for _dg, dspecs in dim_arms
                        ):
                            continue
                        init_val = source_single_field(var_node, "initial_value")
                        init_arms = _macro_initializer_arms(builder, init_val)
                        if not init_arms:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R2", "param_init"),
                                "R2",
                                f"PARAMETER '{raw_name}' requires an initializer expression",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        key = (target_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=EntityKind.DATA,
                                scope=target_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        arena_p = builder.guard_arena()
                        eff_dim_arms = dim_arms if dim_arms else ((arena_p.true(), ()),)
                        _reg_ids: list[MacroExpansionArmID] = []
                        _reg_guards: list[GuardID] = []
                        _reg_external: list[bool] = []
                        for _dim_guard, dim_specs in eff_dim_arms:
                            for _arm_guard, _arm_init, _macro_name, _macro_ext, _arm_id in init_arms:
                                _full_guard = arena_p.and_(
                                    decl_guard, builder.node_guard(var_item.node_id), _dim_guard,
                                    *(() if _arm_guard is None else (_arm_guard,)),
                                )
                                if arena_p.satisfiable(_full_guard) is Proof.NO:
                                    continue
                                arm = CollectedDeclArm(
                                    entity_id=entity_id,
                                    scope_id=target_scope,
                                    var_name=var_name,
                                    guard=_full_guard,
                                    var_type="PARAMETER",
                                    kind_value=0,
                                    kind_name="",
                                    kind_selector_node=None,
                                    kind_selector_token="",
                                    is_parameter=True,
                                    initializer_node=_arm_init,
                                    decl_node_id=child_id,
                                    origin=var_node.origin,
                                    dim_specs=dim_specs,
                                    macro_arm_name=_macro_name,
                                    macro_arm_external=_macro_ext,
                                )
                                builder.add_decl_arm(arm)
                                if _macro_name and isinstance(_arm_id, MacroExpansionArmID):
                                    _reg_ids.append(_arm_id)
                                    _reg_guards.append(_full_guard)
                                    _reg_external.append(_macro_ext)
                        if _reg_ids and len({a[2] for a in init_arms if a[2]}) == 1:
                            _register_macro_parameter_group(
                                builder, _reg_ids, _reg_guards, _reg_external,
                                next(a[2] for a in init_arms if a[2]),
                            )
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    return

                attrs = _extract_attributes(child)
                is_proc_decl = var_type == "PROCEDURE"
                proc_iface = ""
                if is_proc_decl:
                    proc_ret_spec = ""
                    for a in attrs:
                        au = a.upper()
                        if au.startswith("PROCEDURE(") and au.endswith(")"):
                            inner_p = a[10:-1].strip()
                            if inner_p:
                                proc_iface = inner_p.lower()
                        elif au.startswith("PROCEDURE_TYPE(") and au.endswith(")"):
                            inner_t = a[15:-1].strip()
                            if inner_t:
                                proc_ret_spec = f"__type__:{inner_t}"
                    if not proc_iface and proc_ret_spec:
                        proc_iface = proc_ret_spec
                is_attr_stmt = (
                    var_type in ("EXTERNAL", "INTRINSIC", "PROCEDURE") or (
                        var_type == "" and bool(attrs) and all(
                            a in (
                                "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                                "INTENT(IN)", "INTENT(OUT)", "INTENT(INOUT)",
                                "ALLOCATABLE", "POINTER", "TARGET", "CONTIGUOUS",
                                "SAVE", "VOLATILE", "ASYNCHRONOUS", "PROTECTED",
                            )
                            for a in attrs))
                )
                if is_attr_stmt:
                    if is_proc_decl:
                        bad_proc_attrs = [
                            a for a in attrs
                            if a not in _SUPPORTED_ATTRS
                            and a != "POINTER"
                            and not (a.upper().startswith("PROCEDURE(") and a.endswith(")"))
                            and not (a.upper().startswith("PROCEDURE_TYPE(") and a.endswith(")"))
                        ]
                        if bad_proc_attrs:
                            family = _unsupported_family_for_attr(bad_proc_attrs[0])
                            err = builder.mark_unsupported(
                                CellKey(child_id, family, "attribute"),
                                family,
                                f"declaration attribute '{bad_proc_attrs[0]}' is not supported in M2",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            return
                    intent_val, is_opt_attr, is_val_attr, intent_conflict = _classify_decl_attrs(attrs)
                    if intent_conflict:
                        cerr = builder.mark_conflict(
                            CellKey(child_id, "R4", "intent"),
                            "conflicting INTENT attributes in statement",
                            node_id=child_id,
                        ).error
                        dc.error("E_CONFLICT", str(cerr))
                        return
                    is_ext_flag = var_type == "EXTERNAL" or "EXTERNAL" in attrs
                    is_intr_flag = var_type == "INTRINSIC" or "INTRINSIC" in attrs
                    is_ptr_flag = "POINTER" in attrs
                    is_alloc_flag = "ALLOCATABLE" in attrs
                    is_tgt_flag = "TARGET" in attrs
                    is_contig_flag = "CONTIGUOUS" in attrs
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        key = (target_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=(EntityKind.PROCEDURE if (is_ext_flag or is_intr_flag or is_proc_decl)
                                      else EntityKind.DATA),
                                scope=target_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        attr_init_node: NodeID | None = None
                        attr_init_val = source_single_field(var_node, "initial_value")
                        if isinstance(attr_init_val, SourceChild):
                            attr_init_node = attr_init_val.node_id
                        attr_guard = builder.guard_arena().and_(
                            decl_guard, builder.node_guard(var_item.node_id)
                        )
                        proc_cl_val = source_scalar_int(child, "length", 0) if is_proc_decl else 0
                        proc_cl_name = source_scalar_str(child, "length_name").strip().lower() if is_proc_decl else ""
                        proc_cl_inq = source_scalar_bool(child, "length_inquiry", False) if is_proc_decl else False
                        proc_cl_def = source_scalar_bool(child, "length_deferred", False) if is_proc_decl else False
                        proc_cl_spec = source_scalar_bool(child, "length_specified", False) if is_proc_decl else False
                        proc_cl_node: NodeID | None = None
                        proc_cl_assumed = False
                        if is_proc_decl and proc_cl_spec:
                            len_fld_p = source_single_field(child, "length_expr")
                            if isinstance(len_fld_p, SourceChild):
                                proc_cl_node = len_fld_p.node_id
                            elif proc_cl_val == 0 and not proc_cl_name and not proc_cl_def:
                                proc_cl_assumed = True
                        builder.add_decl_arm(
                            CollectedDeclArm(
                                entity_id=entity_id,
                                scope_id=target_scope,
                                var_name=var_name,
                                guard=attr_guard,
                                var_type="",
                                kind_value=0,
                                kind_name="",
                                kind_selector_node=None,
                                kind_selector_token="",
                                char_len_value=proc_cl_val,
                                char_len_name=proc_cl_name,
                                char_len_inquiry=proc_cl_inq,
                                char_len_expr_node=proc_cl_node,
                                char_len_is_assumed=proc_cl_assumed,
                                char_len_deferred=proc_cl_def,
                                is_parameter=False,
                                initializer_node=attr_init_node,
                                decl_node_id=child_id,
                                origin=var_node.origin,
                                intent=intent_val,
                                is_optional=is_opt_attr,
                                is_value=is_val_attr,
                                is_attr_only=True,
                                is_external=is_ext_flag,
                                is_intrinsic=is_intr_flag,
                                is_procedure=is_proc_decl,
                                procedure_interface=proc_iface,
                                is_pointer=is_ptr_flag,
                                is_allocatable=is_alloc_flag,
                                is_target=is_tgt_flag,
                                is_contiguous=is_contig_flag,
                                is_save="SAVE" in attrs,
                            )
                        )
                        if "PUBLIC" in attrs:
                            builder.add_accessibility_record(
                                CollectedAccessibilityRecord(
                                    scope_id=target_scope,
                                    node_id=var_item.node_id,
                                    access="PUBLIC",
                                    names=(var_name,),
                                    guard=attr_guard,
                                )
                            )
                        if "PRIVATE" in attrs:
                            builder.add_accessibility_record(
                                CollectedAccessibilityRecord(
                                    scope_id=target_scope,
                                    node_id=var_item.node_id,
                                    access="PRIVATE",
                                    names=(var_name,),
                                    guard=attr_guard,
                                )
                            )
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    return

                is_standalone_dim = var_type == "DIMENSION" or (
                    var_type == ""
                    and not attrs
                    and any(
                        isinstance(vi, SourceChild)
                        and bool(source_decl_dimension_arms(builder, builder.source_node(vi.node_id), child))
                        for vi in source_field(child, "variables")
                    )
                )
                if is_standalone_dim:
                    bad_dim_attrs = [a for a in attrs if a != "DIMENSION"]
                    if bad_dim_attrs:
                        family = _unsupported_family_for_attr(bad_dim_attrs[0])
                        err = builder.mark_unsupported(
                            CellKey(child_id, family, "attribute"),
                            family,
                            f"declaration attribute '{bad_dim_attrs[0]}' is not supported in M2",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        return
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            err = builder.mark_unsupported(
                                CellKey(child_id, "R2", f"var_{pos}"),
                                "R2",
                                "split declarator list choice requires normalization before M2 collection",
                                child_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        dim_arms = _resolve_decl_dimension_arms(builder, var_node, child)
                        if not dim_arms:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R3", "shape"),
                                "R3",
                                f"DIMENSION statement entry '{raw_name}' requires dimensions",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                        if any(
                            not _validate_decl_dims(
                                builder,
                                dspecs,
                                var_item.node_id,
                                raw_name,
                                dc,
                                is_dummy=var_name in dummy_set,
                                is_cray_pointee=var_name in cray_pointee_set,
                            )
                            for _dg, dspecs in dim_arms
                        ):
                            continue
                        key = (target_scope, var_name)
                        if key in entity_counter:
                            entity_id, _preferred = entity_counter[key]
                        else:
                            entity_id = EntityID(
                                kind=EntityKind.DATA,
                                scope=target_scope,
                                declaration_node=var_item.node_id,
                                item_position=pos,
                            )
                            entity_counter[key] = (entity_id, raw_name)
                            builder.set_entity_name(entity_id, raw_name)
                        arena_d = builder.guard_arena()
                        for _dim_guard, dim_specs in dim_arms:
                            _full_dim_guard = arena_d.and_(
                                decl_guard, builder.node_guard(var_item.node_id), _dim_guard
                            )
                            if arena_d.satisfiable(_full_dim_guard) is Proof.NO:
                                continue
                            arm = CollectedDeclArm(
                                entity_id=entity_id,
                                scope_id=target_scope,
                                var_name=var_name,
                                guard=_full_dim_guard,
                                var_type="DIMENSION",
                                kind_value=0,
                                kind_name="",
                                kind_selector_node=None,
                                kind_selector_token="",
                                is_parameter=False,
                                initializer_node=None,
                                decl_node_id=child_id,
                                origin=var_node.origin,
                                dim_specs=dim_specs,
                            )
                            builder.add_decl_arm(arm)
                        builder.associate_node_record(var_item.node_id, entity_id)
                        builder.associate_node_record(child_id, entity_id)
                    return

                if var_type == "SAVE":
                    save_vars: list[str] = []
                    for var_item in source_field(child, "variables"):
                        if isinstance(var_item, SourceChild) and builder.has_source_node(var_item.node_id):
                            vname = source_scalar_str(builder.source_node(var_item.node_id), "name").strip().lower()
                            if vname:
                                save_vars.append(vname)
                        elif isinstance(var_item, SourceMappingValue):
                            name_entry = next(
                                (e.value for e in var_item.entries if e.key == "name"),
                                None,
                            )
                            if isinstance(name_entry, SourceScalarValue) and isinstance(name_entry.value, str):
                                vname = name_entry.value.strip().lower()
                                if vname:
                                    save_vars.append(vname)
                    common_names_list: list[str] = []
                    s_line = child.origin.source_span.start_line
                    e_line = max(s_line, child.origin.source_span.end_line)
                    sorted_sv_lines, sv_line_toks = _get_file_line_tokens(builder, child.origin.file_id)
                    sv_lo = bisect_left(sorted_sv_lines, s_line)
                    sv_hi = bisect_right(sorted_sv_lines, e_line)
                    stmt_text = "".join(
                        tok.spelling
                        for ln_sv in sorted_sv_lines[sv_lo:sv_hi]
                        for tok in sv_line_toks[ln_sv]
                    )
                    for m_cb in re.finditer(r"/\s*([A-Za-z_][A-Za-z0-9_$]*)\s*/", stmt_text):
                        common_names_list.append(m_cb.group(1).strip().lower())
                    is_bare_save = not save_vars and not common_names_list
                    builder.add_save_stmt_record(
                        CollectedSaveStmtRecord(
                            scope_id=target_scope,
                            node_id=child_id,
                            var_names=tuple(save_vars),
                            common_names=tuple(common_names_list),
                            is_bare=is_bare_save,
                            guard=decl_guard,
                            origin=child.origin,
                        )
                    )
                    return

                if var_type == "NAMELIST":
                    nml_name = source_scalar_str(child, "common_name").strip().lower()
                    nml_vars: list[str] = []
                    for var_item in source_field(child, "variables"):
                        if isinstance(var_item, SourceChild):
                            var_node = builder.source_node(var_item.node_id)
                            vname = source_scalar_str(var_node, "name").strip().lower()
                            if vname:
                                nml_vars.append(vname)
                    if nml_name and nml_vars:
                        builder.add_namelist_record(
                            CollectedNamelistRecord(
                                scope_id=target_scope,
                                node_id=child_id,
                                group_name=nml_name,
                                member_names=tuple(nml_vars),
                                guard=decl_guard,
                                origin=child.origin,
                            )
                        )
                    return

                if var_type == "COMMON":
                    arena_cb = builder.guard_arena()
                    effective_cb_guard = decl_guard
                    if decl_guard != arena_cb.true():
                        act_macros, fdef_macros = _build_macros_for_file(target_scope.file_id)
                        eval_cb = evaluate_guard_in_build(
                            decl_guard, arena_cb, act_macros, fdef_macros
                        )
                        if eval_cb is False:
                            return
                        if eval_cb is True:
                            effective_cb_guard = arena_cb.true()
                    cname = source_scalar_str(child, "common_name").strip().lower()
                    cb_names: list[str] = []
                    cb_nodes: list[NodeID] = []
                    for pos, var_item in enumerate(source_field(child, "variables")):
                        if not isinstance(var_item, SourceChild):
                            continue
                        var_node = builder.source_node(var_item.node_id)
                        raw_name = source_scalar_str(var_node, "name").strip()
                        var_name = raw_name.lower()
                        if not var_name:
                            continue
                        cb_names.append(var_name)
                        cb_nodes.append(var_item.node_id)
                        dim_arms = _resolve_decl_dimension_arms(builder, var_node, child)
                        if dim_arms:
                            if any(
                                not _validate_decl_dims(
                                    builder,
                                    dspecs,
                                    var_item.node_id,
                                    raw_name,
                                    dc,
                                    is_dummy=var_name in dummy_set,
                                )
                                for _dg, dspecs in dim_arms
                            ):
                                continue
                            key = (target_scope, var_name)
                            if key in entity_counter:
                                entity_id, _preferred = entity_counter[key]
                            else:
                                entity_id = EntityID(
                                    kind=EntityKind.DATA,
                                    scope=target_scope,
                                    declaration_node=var_item.node_id,
                                    item_position=pos,
                                )
                                entity_counter[key] = (entity_id, raw_name)
                                builder.set_entity_name(entity_id, raw_name)
                            for _dim_guard, dim_specs in dim_arms:
                                _full_cb_guard = arena_cb.and_(
                                    effective_cb_guard, builder.node_guard(var_item.node_id), _dim_guard
                                )
                                if arena_cb.satisfiable(_full_cb_guard) is Proof.NO:
                                    continue
                                arm = CollectedDeclArm(
                                    entity_id=entity_id,
                                    scope_id=target_scope,
                                    var_name=var_name,
                                    guard=_full_cb_guard,
                                    var_type="DIMENSION",
                                    kind_value=0,
                                    kind_name="",
                                    kind_selector_node=None,
                                    kind_selector_token="",
                                    is_parameter=False,
                                    initializer_node=None,
                                    decl_node_id=child_id,
                                    origin=var_node.origin,
                                    dim_specs=dim_specs,
                                )
                                builder.add_decl_arm(arm)
                            builder.associate_node_record(var_item.node_id, entity_id)
                    if cb_names:
                        builder.add_common_block(
                            CollectedCommonBlockRecord(
                                block_name=cname,
                                scope_id=target_scope,
                                node_id=child_id,
                                member_names=tuple(cb_names),
                                member_nodes=tuple(cb_nodes),
                                guard=effective_cb_guard,
                                origin=child.origin,
                            )
                        )
                    return

                if not _is_supported_decl_type(var_type):
                    family = _unsupported_family_for_type(var_type)
                    err = builder.mark_unsupported(
                        CellKey(child_id, family, "type"),
                        family,
                        f"declaration type '{var_type}' is not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    return

                bad_attrs = [attr for attr in attrs if attr not in _SUPPORTED_ATTRS]
                if bad_attrs:
                    family = _unsupported_family_for_attr(bad_attrs[0])
                    err = builder.mark_unsupported(
                        CellKey(child_id, family, "attribute"),
                        family,
                        f"declaration attribute '{bad_attrs[0]}' is not supported in M2",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    return
                is_parameter = "PARAMETER" in attrs
                intent_val, is_opt_attr, is_val_attr, intent_conflict = _classify_decl_attrs(attrs)
                if intent_conflict:
                    cerr = builder.mark_conflict(
                        CellKey(child_id, "R4", "intent"),
                        "conflicting INTENT attributes in declaration",
                        node_id=child_id,
                    ).error
                    dc.error("E_CONFLICT", str(cerr))
                    return

                kind_value = source_scalar_int(child, "kind", 0)
                if var_type == "BYTE":
                    var_type = "INTEGER"
                    if kind_value == 0:
                        kind_value = 1
                kind_name = source_scalar_str(child, "kind_name").strip().lower()
                kind_selector_node: NodeID | None = None
                kind_selector_token = ""
                ks_field = source_single_field(child, "kind_selector")
                if isinstance(ks_field, SourceTypeSelectorSyntax):
                    if isinstance(ks_field.expression, SourceChild):
                        kind_selector_node = ks_field.expression.node_id
                    elif isinstance(ks_field.expression, SourceToken):
                        kind_selector_token = ks_field.expression.spelling.strip()
                kind_value, kind_selector_token = normalize_complex_star_kind(
                    var_type, kind_value, kind_selector_token, ks_field
                )

                decl_len_val = 0
                decl_len_name = ""
                decl_len_inq = False
                decl_len_spec = False
                decl_len_deferred = False
                decl_len_expr_node: NodeID | None = None
                # One entry per guarded LEN selector arm:
                # (guard, value, name, inquiry, expr_node, deferred).
                decl_len_port_arms: list[
                    tuple[GuardID, int, str, bool, NodeID | None, bool]
                ] | None = None
                if var_type == "CHARACTER":
                    decl_len_deferred = source_scalar_bool(child, "length_deferred", False)
                    decl_len_val = source_scalar_int(child, "length", 0)
                    decl_len_name = source_scalar_str(child, "length_name").strip().lower()
                    decl_len_inq = source_scalar_bool(child, "length_inquiry", False)
                    decl_len_spec = source_scalar_bool(child, "length_specified", False)
                    ls_field = source_single_field(child, "length_selector")
                    if isinstance(ls_field, SourceTypeSelectorSyntax):
                        ls_expr = ls_field.expression
                        port_arms = source_char_len_selector_arms(builder, ls_field, child_id)
                        if isinstance(ls_expr, SourceSequenceValue) and len(ls_expr.items) >= 2:
                            kind_part = ls_expr.items[1]
                            if isinstance(kind_part, SourceChild) and kind_selector_node is None:
                                kind_selector_node = kind_part.node_id
                            elif isinstance(kind_part, SourceToken) and not kind_selector_token:
                                kind_selector_token = kind_part.spelling.strip()
                        if len(port_arms) > 1:
                            decl_len_port_arms = []
                            for _len_g, _len_item in port_arms:
                                _lval = decl_len_val
                                _lname = decl_len_name
                                _linq = decl_len_inq
                                _ldef = decl_len_deferred
                                _lexpr: NodeID | None = None
                                if isinstance(_len_item, SourceChild):
                                    _lexpr = _len_item.node_id
                                elif isinstance(_len_item, SourceToken):
                                    _tok = _len_item.spelling.strip()
                                    if _tok.isdigit():
                                        _lval = int(_tok)
                                    elif _tok == ":":
                                        _ldef = True
                                    elif _tok == "*":
                                        _lval = -1
                                decl_len_port_arms.append((_len_g, _lval, _lname, _linq, _lexpr, _ldef))
                        else:
                            len_part = port_arms[0][1]
                            if isinstance(len_part, SourceChild):
                                decl_len_expr_node = len_part.node_id
                            elif isinstance(len_part, SourceToken) and len_part.spelling.strip().isdigit():
                                decl_len_val = int(len_part.spelling.strip())
                            elif isinstance(len_part, SourceToken) and len_part.spelling.strip() == ":":
                                decl_len_deferred = True

                var_items = list(source_field(child, "variables"))
                if (
                    len(var_items) > 1
                    and var_type not in (
                        "", "IMPLICIT", "PARAMETER", "DIMENSION", "COMMON",
                        "EQUIVALENCE", "NAMELIST", "SAVE", "DATA",
                        "EXTERNAL", "INTRINSIC", "PUBLIC", "PRIVATE",
                    )
                    and all(isinstance(vi, SourceChild) and builder.has_source_node(vi.node_id) for vi in var_items)
                ):
                    def _is_bare_decl(vn: SourceNode) -> bool:
                        if source_decl_dimension_arms(builder, vn, child):
                            return False
                        if source_scalar_bool(vn, "length_specified", False):
                            return False
                        init_v = source_single_field(vn, "initial_value")
                        if init_v is not None and not isinstance(init_v, NoSourceValue):
                            return False
                        ls_v = source_single_field(vn, "length_selector")
                        if ls_v is not None and not isinstance(ls_v, NoSourceValue):
                            return False
                        return True

                    merged_items: list[tuple[SourceChild, str]] = []

                    def _line_tokens(fid: FileID, line_no: int) -> list[tuple[int, int, str]]:
                        return _get_stripped_line_tokens(builder, fid, line_no)

                    for vi in var_items:
                        assert isinstance(vi, SourceChild)
                        vn = builder.source_node(vi.node_id)
                        rname = source_scalar_str(vn, "name").strip()
                        if (
                            merged_items
                            and rname
                            and _is_bare_decl(vn)
                        ):
                            prev_vi, prev_name = merged_items[-1]
                            prev_vn = builder.source_node(prev_vi.node_id)
                            ps = prev_vn.origin.source_span
                            cs = vn.origin.source_span
                            if (
                                prev_name
                                and _is_bare_decl(prev_vn)
                                and prev_vn.origin.file_id == vn.origin.file_id
                                and ps.start_line == ps.end_line == cs.start_line == cs.end_line
                                and ps.end_column <= cs.start_column
                            ):
                                ltoks = _line_tokens(vn.origin.file_id, cs.start_line)
                                sep_toks = [
                                    sp_t
                                    for tc0, tc1, sp_t in ltoks
                                    if tc1 >= ps.end_column and tc0 <= cs.start_column and sp_t in (",", "(", ")", "=", "*", "/", "::")
                                ]
                                if ltoks and not sep_toks:
                                    merged_items[-1] = (prev_vi, prev_name + rname)
                                    continue
                        merged_items.append((vi, rname))
                else:
                    merged_items = [
                        (
                            vi,
                            source_scalar_str(builder.source_node(vi.node_id), "name").strip()
                            if builder.has_source_node(vi.node_id)
                            else "",
                        )
                        for vi in var_items
                        if isinstance(vi, SourceChild)
                    ]

                for pos, (var_item, merged_raw_name) in enumerate(merged_items):
                    if not isinstance(var_item, SourceChild):
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R2", f"var_{pos}"),
                            "R2",
                            "split declarator list choice requires normalization before M2 collection",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue
                    var_node = builder.source_node(var_item.node_id)
                    raw_name = merged_raw_name or source_scalar_str(var_node, "name").strip()
                    var_name = raw_name.lower()
                    if not var_name:
                        continue
                    if (
                        unit.unit_kind == "Function"
                        and unit.has_explicit_result_clause
                        and var_name == unit.name
                    ):
                        cerr = builder.mark_conflict(
                            CellKey(var_item.node_id, "R4", "result_shadow"),
                            f"function name '{raw_name}' cannot be declared when RESULT('{unit.result_name}') is specified",
                            subject=unit.proc_entity_id,
                            guard=decl_guard,
                            node_id=var_item.node_id,
                        ).error
                        dc.error("E_CONFLICT", str(cerr))
                        continue
                    dim_arms = _resolve_decl_dimension_arms(builder, var_node, child)
                    if any(
                        not _validate_decl_dims(
                            builder,
                            dspecs,
                            var_item.node_id,
                            raw_name,
                            dc,
                            is_dummy=var_name in dummy_set,
                            is_parameter=is_parameter,
                            is_cray_pointee=var_name in cray_pointee_set,
                        )
                        for _dg, dspecs in dim_arms
                    ):
                        continue
                    from_fn_hdr = False
                    if (
                        unit.unit_kind == "Function"
                        and var_type == "CHARACTER"
                        and var_name == unit.result_name
                        and not seen_header_char_decl
                        and child.origin.file_id == unit_node.origin.file_id
                        and child.origin.source_span.start_line == unit_node.origin.source_span.start_line
                    ):
                        from_fn_hdr = True
                        seen_header_char_decl = True
                    v_len_val = 0
                    v_len_name = ""
                    v_len_inq = False
                    v_len_expr: NodeID | None = None
                    v_is_assumed = False
                    v_is_deferred = decl_len_deferred
                    # One entry per guarded LEN selector arm:
                    # (guard, value, name, inquiry, expr_node, assumed, deferred).
                    v_len_arms: list[
                        tuple[GuardID, int, str, bool, NodeID | None, bool, bool]
                    ] | None = None
                    if var_type == "CHARACTER":
                        var_ls = source_single_field(var_node, "length_selector")
                        var_cl = source_scalar_int(var_node, "char_len", 0)

                        def _var_len_from_selector_item(
                            first: object,
                        ) -> tuple[int, str, bool, NodeID | None, bool, bool]:
                            _vv = 0
                            _vname = ""
                            _vinq = False
                            _vexpr: NodeID | None = None
                            _vassumed = False
                            _vdeferred = decl_len_deferred
                            if isinstance(first, SourceChild):
                                _vexpr = first.node_id
                            elif isinstance(first, SourceToken) and first.spelling.strip() == ":":
                                _vdeferred = True
                            elif isinstance(first, SourceToken) and first.spelling.strip().isdigit():
                                _vv = int(first.spelling.strip())
                            elif (
                                var_cl == -1
                                or (isinstance(first, SourceToken) and first.spelling.strip() == "*")
                                or isinstance(first, NoSourceValue)
                            ):
                                _vassumed = True
                            return (_vv, _vname, _vinq, _vexpr, _vassumed, _vdeferred)

                        def _var_len_from_decl_arm(
                            _dval: int,
                            _dname: str,
                            _dinq: bool,
                            _dexpr: NodeID | None,
                            _ddeferred: bool,
                        ) -> tuple[int, str, bool, NodeID | None, bool, bool]:
                            _vv = 0
                            _vname = _dname
                            _vinq = _dinq
                            _vexpr = _dexpr
                            _vassumed = False
                            _vdeferred = _ddeferred
                            if _dval > 0:
                                _vv = _dval
                            elif _dval == -1 or var_cl == -1:
                                if _vexpr is None and not _vname:
                                    _vassumed = True
                            elif (
                                from_fn_hdr
                                and _vexpr is None
                                and not _vname
                                and (
                                    unit.prefix_return_len_is_assumed
                                    or unit.prefix_return_len_node is not None
                                    or unit.prefix_return_len > 0
                                )
                            ):
                                if unit.prefix_return_len_is_assumed:
                                    _vassumed = True
                                elif unit.prefix_return_len_node is not None:
                                    _vexpr = unit.prefix_return_len_node
                                elif unit.prefix_return_len > 0:
                                    _vv = unit.prefix_return_len
                            elif not decl_len_spec and _vexpr is None and not _vname:
                                _vv = 1
                            return (_vv, _vname, _vinq, _vexpr, _vassumed, _vdeferred)

                        if isinstance(var_ls, SourceTypeSelectorSyntax):
                            _port_arms = source_char_len_selector_arms(builder, var_ls, var_item.node_id)
                            if len(_port_arms) > 1:
                                v_len_arms = [
                                    (_lg, *_var_len_from_selector_item(_litem))
                                    for _lg, _litem in _port_arms
                                ]
                            else:
                                (
                                    v_len_val,
                                    v_len_name,
                                    v_len_inq,
                                    v_len_expr,
                                    v_is_assumed,
                                    v_is_deferred,
                                ) = _var_len_from_selector_item(_port_arms[0][1])
                        elif var_cl > 0 and (var_cl != decl_len_val or decl_len_val == 0):
                            v_len_val = var_cl
                        elif decl_len_port_arms is not None:
                            v_len_arms = [
                                (
                                    _lg,
                                    *_var_len_from_decl_arm(_lv, _lnm, _liq, _lex, _ldf),
                                )
                                for _lg, _lv, _lnm, _liq, _lex, _ldf in decl_len_port_arms
                            ]
                        else:
                            (
                                v_len_val,
                                v_len_name,
                                v_len_inq,
                                v_len_expr,
                                v_is_assumed,
                                v_is_deferred,
                            ) = _var_len_from_decl_arm(
                                decl_len_val,
                                decl_len_name,
                                decl_len_inq,
                                decl_len_expr_node,
                                decl_len_deferred,
                            )
                    elif source_scalar_int(var_node, "char_len", 0) != 0:
                        err = builder.mark_unsupported(
                            CellKey(var_item.node_id, "R3", "char_len"),
                            "R3",
                            f"character length declarations are not supported in M2: '{raw_name}'",
                            var_item.node_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                        continue

                    init_val = source_single_field(var_node, "initial_value")
                    init_node = init_val.node_id if isinstance(init_val, SourceChild) else None
                    if is_parameter:
                        init_arms = _macro_initializer_arms(builder, init_val)
                        if not init_arms:
                            err = builder.mark_unsupported(
                                CellKey(var_item.node_id, "R2", "param_init"),
                                "R2",
                                f"PARAMETER '{raw_name}' requires an initializer expression",
                                var_item.node_id,
                            ).error
                            dc.error("E_UNSUP", str(err))
                            continue
                    else:
                        init_arms = [(None, init_node, "", False, None)]

                    key = (target_scope, var_name)
                    is_proc_var = "EXTERNAL" in attrs and "POINTER" in attrs
                    if key in entity_counter:
                        entity_id, preferred = entity_counter[key]
                    else:
                        entity_id = EntityID(
                            kind=EntityKind.PROCEDURE if is_proc_var else EntityKind.DATA,
                            scope=target_scope,
                            declaration_node=var_item.node_id,
                            item_position=pos,
                        )
                        preferred = raw_name
                        entity_counter[key] = (entity_id, preferred)
                        builder.set_entity_name(entity_id, preferred)

                    arena_v = builder.guard_arena()
                    eff_dim_arms2 = dim_arms if dim_arms else ((arena_v.true(), ()),)
                    _arm_specs = init_arms
                    _len_arm_specs = (
                        v_len_arms
                        if v_len_arms is not None
                        else [(
                            arena_v.true(), v_len_val, v_len_name, v_len_inq,
                            v_len_expr, v_is_assumed, v_is_deferred,
                        )]
                    )
                    _reg_ids2: list[MacroExpansionArmID] = []
                    _reg_guards2: list[GuardID] = []
                    _reg_external2: list[bool] = []
                    for _dim_guard, dim_specs in eff_dim_arms2:
                        for _arm_guard, _arm_init, _macro_name, _macro_ext, _arm_id in _arm_specs:
                            for (
                                _len_guard, _lv_val, _lv_name, _lv_inq,
                                _lv_expr, _lv_assumed, _lv_deferred,
                            ) in _len_arm_specs:
                                _full_guard = arena_v.and_(
                                    decl_guard, builder.node_guard(var_item.node_id), _dim_guard,
                                    _len_guard,
                                    *(() if _arm_guard is None else (_arm_guard,)),
                                )
                                if arena_v.satisfiable(_full_guard) is Proof.NO:
                                    continue
                                arm = CollectedDeclArm(
                                    entity_id=entity_id,
                                    scope_id=target_scope,
                                    var_name=var_name,
                                    guard=_full_guard,
                                    var_type=var_type,
                                    kind_value=kind_value,
                                    kind_name=kind_name,
                                    kind_selector_node=kind_selector_node,
                                    kind_selector_token=kind_selector_token,
                                    is_parameter=is_parameter,
                                    initializer_node=_arm_init,
                                    decl_node_id=child_id,
                                    origin=var_node.origin,
                                    char_len_value=_lv_val,
                                    char_len_name=_lv_name,
                                    char_len_inquiry=_lv_inq,
                                    char_len_expr_node=_lv_expr,
                                    char_len_is_assumed=_lv_assumed,
                                    dim_specs=dim_specs,
                                    intent=intent_val,
                                    is_optional=is_opt_attr,
                                    is_value=is_val_attr,
                                    is_from_function_header=from_fn_hdr,
                                    is_external="EXTERNAL" in attrs,
                                    is_procedure=is_proc_var,
                                    is_pointer="POINTER" in attrs,
                                    is_allocatable="ALLOCATABLE" in attrs,
                                    is_target="TARGET" in attrs,
                                    is_contiguous="CONTIGUOUS" in attrs,
                                    char_len_deferred=_lv_deferred,
                                    is_save="SAVE" in attrs,
                                    macro_arm_name=_macro_name,
                                    macro_arm_external=_macro_ext,
                                )
                                builder.add_decl_arm(arm)
                                if (
                                    _macro_name
                                    and isinstance(_arm_id, MacroExpansionArmID)
                                ):
                                    if _arm_id in _reg_ids2:
                                        _rgi = _reg_ids2.index(_arm_id)
                                        _reg_guards2[_rgi] = arena_v.or_(
                                            _reg_guards2[_rgi], _full_guard
                                        )
                                    else:
                                        _reg_ids2.append(_arm_id)
                                        _reg_guards2.append(_full_guard)
                                        _reg_external2.append(_macro_ext)
                    if _reg_ids2 and len({a[2] for a in _arm_specs if a[2]}) == 1:
                        _register_macro_parameter_group(
                            builder, _reg_ids2, _reg_guards2, _reg_external2,
                            next(a[2] for a in _arm_specs if a[2]),
                        )
                    var_full_guard = arena_v.and_(decl_guard, builder.node_guard(var_item.node_id))
                    if "PUBLIC" in attrs:
                        builder.add_accessibility_record(
                            CollectedAccessibilityRecord(
                                scope_id=target_scope,
                                node_id=var_item.node_id,
                                access="PUBLIC",
                                names=(var_name,),
                                guard=var_full_guard,
                            )
                        )
                    if "PRIVATE" in attrs:
                        builder.add_accessibility_record(
                            CollectedAccessibilityRecord(
                                scope_id=target_scope,
                                node_id=var_item.node_id,
                                access="PRIVATE",
                                names=(var_name,),
                                guard=var_full_guard,
                            )
                        )
                    builder.associate_node_record(var_item.node_id, entity_id)
                    builder.associate_node_record(child_id, entity_id)

            def _collect_nested_formats(root_id: NodeID, target_scope: ScopeID) -> None:
                root_node = builder.source_node(root_id)
                rtag = str(root_node.node_id.structural_path[1]) if len(root_node.node_id.structural_path) > 1 else ""
                if rtag in ("Format", "BlockConstruct"):
                    return

                def _non_block_node(nid: NodeID) -> SourceNode | None:
                    if not builder.has_source_node(nid):
                        return None
                    sn = builder.source_node(nid)
                    stag = str(sn.node_id.structural_path[1]) if len(sn.node_id.structural_path) > 1 else ""
                    if stag == "BlockConstruct":
                        return None
                    return sn

                for nested_id in iter_source_nested_stmt_ids(SourceChild(root_id), _non_block_node):
                    if nested_id == root_id:
                        continue
                    nnode = builder.source_node(nested_id)
                    ntag = str(nnode.node_id.structural_path[1]) if len(nnode.node_id.structural_path) > 1 else ""
                    if ntag == "Format":
                        _collect_node_decl(nested_id, target_scope)

            for _phase, child_id in iter_unit_body_nodes(builder, unit_node):
                _collect_node_decl(child_id, unit.unit_scope)
                _collect_nested_formats(child_id, unit.unit_scope)

            pending_blocks = list(builder.blocks_in_scope(unit.unit_scope))
            while pending_blocks:
                blk = pending_blocks.pop(0)
                blk_node = builder.source_node(blk.block_node_id)
                for b_nid in _iter_block_body_node_ids(builder, blk_node):
                    _collect_node_decl(b_nid, blk.block_scope)
                    _collect_nested_formats(b_nid, blk.block_scope)
                pending_blocks.extend(builder.blocks_in_scope(blk.block_scope))

            contained_guards = contained_guards_by_parent.get(unit.unit_scope, {})
            derived_type_names = {
                dt.name for dt in builder.derived_types() if dt.scope_id == unit.unit_scope
            }
            all_dummy_set = {d.lower() for d in unit.dummy_names}
            for ent_u in unit.entries:
                all_dummy_set.update(d.lower() for d in ent_u.dummy_names)
            for iface_rec in builder.interfaces_in_scope(unit.unit_scope):
                for ent_idx, ent in enumerate(iface_rec.entries):
                    pname = ent.proc_name.strip().lower()
                    if not pname or pname == unit.name or ent.is_module_procedure or pname in derived_type_names:
                        continue
                    cont_g = contained_guards.get(pname, arena_dc.false())
                    uncov_g = arena_dc.and_(ent.guard, arena_dc.not_(cont_g))
                    if arena_dc.satisfiable(uncov_g) is Proof.NO:
                        continue
                    is_dum_proc = pname in all_dummy_set
                    key = (unit.unit_scope, pname)
                    existing_arms = builder.decl_arms_for_key(unit.unit_scope, pname)
                    proc_arms = [a for a in existing_arms if a.is_procedure or a.is_external]
                    if proc_arms:
                        proc_cov = arena_dc.or_(*(a.guard for a in proc_arms))
                        uncov_g = arena_dc.and_(uncov_g, arena_dc.not_(proc_cov))
                        if arena_dc.satisfiable(uncov_g) is Proof.NO:
                            continue
                    is_attr_ptr_proc = (
                        bool(existing_arms)
                        and all(a.is_attr_only for a in existing_arms)
                        and any(a.is_pointer for a in existing_arms)
                    )
                    if iface_rec.is_abstract and unit.unit_scope.kind is ScopeKind.MODULE and not is_dum_proc and not is_attr_ptr_proc:
                        continue
                    if not is_dum_proc and existing_arms and not is_attr_ptr_proc and not proc_arms:
                        continue
                    if key in entity_counter:
                        entity_id, _ = entity_counter[key]
                    else:
                        entity_id = EntityID(
                            kind=EntityKind.PROCEDURE,
                            scope=unit.unit_scope,
                            declaration_node=ent.node_id,
                            item_position=ent_idx,
                        )
                        entity_counter[key] = (entity_id, pname)
                        builder.set_entity_name(entity_id, pname)
                    builder.add_decl_arm(
                        CollectedDeclArm(
                            entity_id=entity_id,
                            scope_id=unit.unit_scope,
                            var_name=pname,
                            guard=uncov_g,
                            var_type="",
                            kind_value=0,
                            kind_name="",
                            kind_selector_node=None,
                            kind_selector_token="",
                            is_parameter=False,
                            initializer_node=None,
                            decl_node_id=ent.node_id,
                            origin=iface_rec.origin,
                            is_attr_only=True,
                            is_external=True,
                            is_procedure=True,
                            procedure_interface=pname,
                        )
                    )

        # Statement-function detection runs AFTER all units' declarations and USE statements
        # have been collected, so USE-imported arrays in any module ordering are visible.
        use_by_scope_sf: dict[ScopeID, list[CollectedUseRecord]] = {}
        for ur_sf in builder.all_use_records():
            use_by_scope_sf.setdefault(ur_sf.scope_id, []).append(ur_sf)
        decls_map_sf = builder.scope_decls_by_key()
        for unit in all_units_dc:
            unit_node = builder.source_node(unit.unit_node_id)
            if builder.is_external_file(unit.unit_node_id.origin.file_id):
                continue
            arena = builder.guard_arena()
            executable_guard = arena.false()
            for phase, stmt_id in iter_unit_body_nodes(builder, unit_node):
                if phase.value not in ("execution", "guarded"):
                    continue
                stmt = builder.source_node(stmt_id)
                if stmt.kind is SourceNodeKind.DECLARATION:
                    continue
                stmt_guard = builder.node_guard(stmt_id)
                eligible_guard = arena.and_(stmt_guard, arena.not_(executable_guard))
                if arena.satisfiable(eligible_guard) is Proof.NO:
                    continue
                path = stmt.node_id.structural_path
                if len(path) < 2 or path[1] != "Assignment":
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                target = source_single_field(stmt, "target")
                value = source_single_field(stmt, "value")
                if not isinstance(target, SourceChild) or not isinstance(value, SourceChild):
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                target_node = builder.source_node(target.node_id)
                tpath = target_node.node_id.structural_path
                if len(tpath) < 2 or tpath[1] != "ArrayRef":
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                parts = source_array_subscripts(target_node)
                if parts is None or not parts[0]:
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                name, subscripts = parts
                assert name is not None
                low_sf_target = name.lower()
                key = (unit.unit_scope, low_sf_target)
                arms = builder.decl_arms_for_key(unit.unit_scope, low_sf_target)
                is_declared_array = any(
                    arm.dim_specs and arena.satisfiable(arena.and_(eligible_guard, arm.guard)) is not Proof.NO
                    for arm in arms
                )
                if not is_declared_array and not arms:
                    walk_sf: ScopeID | None = unit.unit_scope
                    while walk_sf is not None and not is_declared_array:
                        if walk_sf != unit.unit_scope:
                            w_arms = decls_map_sf.get((walk_sf, low_sf_target), ())
                            if any(
                                a.dim_specs and arena.satisfiable(arena.and_(eligible_guard, a.guard)) is not Proof.NO
                                for a in w_arms
                            ):
                                is_declared_array = True
                                break
                            if w_arms:
                                break
                        for ur_sf in use_by_scope_sf.get(walk_sf, ()):
                            if arena.satisfiable(arena.and_(eligible_guard, ur_sf.guard)) is Proof.NO:
                                continue
                            orig_sf_name: str | None = None
                            if ur_sf.only_flag:
                                for loc_n, orig_n in ur_sf.rename_pairs:
                                    if loc_n == low_sf_target:
                                        orig_sf_name = orig_n
                                        break
                            else:
                                renamed = [orig_n for loc_n, orig_n in ur_sf.rename_pairs if loc_n == low_sf_target]
                                orig_sf_name = renamed[0] if renamed else low_sf_target
                            if orig_sf_name is None:
                                continue
                            m_scope_sf = mod_scope_by_name_sf.get(ur_sf.module_name)
                            if m_scope_sf is not None:
                                m_arms_sf = decls_map_sf.get((m_scope_sf, orig_sf_name), ())
                                if any(a.dim_specs for a in m_arms_sf):
                                    is_declared_array = True
                                    break
                        walk_sf = builder.parent_scope_of(walk_sf)
                if is_declared_array:
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                dummy_ids: list[NodeID] = []
                dummy_names: list[str] = []
                for sub in subscripts:
                    if sub.is_range or sub.expr_node is None:
                        break
                    dummy = builder.source_node(sub.expr_node)
                    dpath = dummy.node_id.structural_path
                    if len(dpath) < 2 or dpath[1] != "Identifier":
                        break
                    dummy_name = source_scalar_str(dummy, "name").strip().lower()
                    if not dummy_name:
                        break
                    dummy_ids.append(sub.expr_node)
                    dummy_names.append(dummy_name)
                if len(dummy_names) != len(subscripts):
                    executable_guard = arena.or_(executable_guard, stmt_guard)
                    continue
                if arena.implies(stmt_guard, eligible_guard) is not Proof.YES:
                    err = builder.mark_unsupported(CellKey(stmt_id, "R4", "stmt_func_phase"), "R4",
                        "statement function and executable assignment share a source node under different guards",
                        stmt_id).error
                    dc.error("E_UNSUP", str(err))
                    continue
                if len(set(dummy_names)) != len(dummy_names):
                    err = builder.mark_conflict(CellKey(stmt_id, "R4", "stmt_func_dummies"),
                                                "duplicate statement-function dummy",
                                                node_id=stmt_id).error
                    dc.error("E_CONFLICT", str(err))
                    continue
                entity = entity_counter[key][0] if key in entity_counter else EntityID(
                    EntityKind.PROCEDURE, unit.unit_scope, stmt_id, 0)
                builder.set_entity_name(entity, name)
                dummy_scope = ScopeID(unit.file_id, unit.unit_scope, ScopeKind.SYNTHETIC, stmt_id)
                builder.add_scope(dummy_scope)
                dummy_entities = tuple(EntityID(EntityKind.DATA, dummy_scope, nid, pos)
                                       for pos, nid in enumerate(dummy_ids))
                for entity_id, dummy_name in zip(dummy_entities, dummy_names):
                    builder.set_entity_name(entity_id, dummy_name)
                builder.add_stmt_func(CollectedStmtFuncRecord(
                    entity, unit.unit_scope, name.lower(), eligible_guard,
                    stmt_id, value.node_id, tuple(dummy_names), tuple(dummy_ids),
                    dummy_entities, stmt.origin))

        # Inherit missing dummy/interface declarations for separate MODULE PROCEDUREs in SUBMODULEs or MODULEs.
        modules_by_name_dc: dict[str, list[Any]] = {}
        units_by_scope_dc = {u.unit_scope: u for u in builder.units()}
        for u_dc in all_units_dc:
            if u_dc.unit_kind == "Module":
                modules_by_name_dc.setdefault(u_dc.name, []).append(u_dc)

        for unit in all_units_dc:
            if not (
                unit.is_module_procedure
                and unit.parent_scope is not None
                and unit.parent_scope.kind in (ScopeKind.SUBMODULE, ScopeKind.MODULE)
            ):
                continue
            parent_u = units_by_scope_dc.get(unit.parent_scope)
            if unit.parent_scope.kind is ScopeKind.MODULE:
                search_mod_scopes = [unit.parent_scope]
            else:
                anc_name = (
                    parent_u.ancestor_module_name
                    if parent_u is not None and parent_u.ancestor_module_name
                    else unit.enclosing_module_name
                )
                search_mod_scopes = [anc_u.unit_scope for anc_u in modules_by_name_dc.get(anc_name, ())]
            matched_iproc = None
            for mscope in search_mod_scopes:
                for irec in builder.interfaces_in_scope(mscope):
                    for ip in irec.entries:
                        if ip.proc_name == unit.name and ip.is_module_procedure:
                            matched_iproc = ip
                            break
                    if matched_iproc is not None:
                        break
                if matched_iproc is not None:
                    break
            if matched_iproc is None:
                continue
            for d_idx, dname in enumerate(unit.dummy_names):
                d_key = (unit.unit_scope, dname)
                existing_d = builder.decl_arms_for_key(unit.unit_scope, dname)
                d_attrs = matched_iproc.param_attrs.get(dname, ())
                is_proc_d = "EXTERNAL" in d_attrs or any(pa.upper().startswith("PROCEDURE") for pa in d_attrs)
                if existing_d and not (is_proc_d and not any(a.is_procedure or a.is_external for a in existing_d)):
                    continue
                if d_key in entity_counter:
                    eid_d, _ = entity_counter[d_key]
                else:
                    eid_d = EntityID(
                        kind=EntityKind.PROCEDURE if is_proc_d else EntityKind.DATA,
                        scope=unit.unit_scope,
                        declaration_node=unit.dummy_node_ids[d_idx] if d_idx < len(unit.dummy_node_ids) else unit.unit_node_id,
                        item_position=d_idx,
                    )
                    entity_counter[d_key] = (eid_d, dname)
                    builder.set_entity_name(eid_d, dname)
                raw_vt = matched_iproc.param_types.get(dname, "")
                intent_d = ""
                proc_iface_d = ""
                for a in d_attrs:
                    if a.startswith("INTENT(") and a.endswith(")"):
                        intent_d = a[7:-1].strip().upper()
                    elif a.upper().startswith("PROCEDURE(") and a.endswith(")"):
                        proc_iface_d = a[10:-1].strip().lower()
                builder.add_decl_arm(
                    CollectedDeclArm(
                        entity_id=eid_d,
                        scope_id=unit.unit_scope,
                        var_name=dname,
                        guard=builder.node_guard(unit.unit_node_id),
                        var_type=raw_vt if not is_proc_d else "",
                        kind_value=0,
                        kind_name="",
                        kind_selector_node=None,
                        kind_selector_token="",
                        is_parameter=False,
                        initializer_node=None,
                        decl_node_id=unit.dummy_node_ids[d_idx] if d_idx < len(unit.dummy_node_ids) else unit.unit_node_id,
                        origin=builder.source_node(unit.unit_node_id).origin,
                        is_attr_only=is_proc_d or not bool(raw_vt),
                        intent=intent_d,
                        is_optional="OPTIONAL" in d_attrs,
                        is_value="VALUE" in d_attrs,
                        is_external=is_proc_d,
                        is_procedure=is_proc_d,
                        procedure_interface=(
                            proc_iface_d
                            if proc_iface_d
                            else f"__type__:{raw_vt}"
                            if (is_proc_d and raw_vt)
                            else ""
                        ),
                        char_len_value=matched_iproc.param_lengths.get(dname, 0),
                    )
                )

        ctx.declarations_collected = builder.issue_stage_token("declaration-collect", self.name)
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)
