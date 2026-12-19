"""WP2.5 Pass 4: compute module DAG, visibility, USE/host association closure, and internal-proc SCCs."""

from __future__ import annotations

from collections import deque
from dataclasses import replace
from typing import Any

from alforce.hir.associations import (
    CollectedUseRecord,
    IntrinsicModuleEntitySpec,
    build_intrinsic_module_specs,
)
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedInterfaceRecord,
    CollectedUnitRecord,
    SemanticBuilder,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_values import ConfigDomainStatus, EntityID, EntityKind, GuardID, InvalidSubdomainRecord, ScopeID, ScopeKind
from alforce.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceMacroEnvironmentEvent,
    SourceSequenceValue,
    SourceUnitBodySyntax,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


def _collect_local_entity_map(
    builder: SemanticBuilder,
    arena: GuardArena,
) -> dict[ScopeID, dict[str, list[tuple[EntityID, GuardID]]]]:
    local: dict[ScopeID, dict[str, list[tuple[EntityID, GuardID]]]] = {}
    for (scope_id, var_name), arms in builder.scope_decls_by_key().items():
        typed_arms = [
            arm for arm in arms
            if (not arm.is_attr_only or arm.is_procedure or arm.is_external or arm.is_intrinsic)
            and arm.var_type not in ("PARAMETER", "DIMENSION")
        ]
        if not typed_arms:
            param_only_arms = [arm for arm in arms if arm.is_parameter]
            if param_only_arms:
                g_p = arena.or_(*(arm.guard for arm in param_only_arms))
                local.setdefault(scope_id, {}).setdefault(var_name, []).append(
                    (param_only_arms[0].entity_id, g_p)
                )
            continue
        # A PARAMETER arm without a type spec (e.g. attribute-only) still binds
        # the name locally under its own guard.
        g = arena.or_(
            *(arm.guard for arm in typed_arms),
            *(arm.guard for arm in arms if arm.is_parameter),
        )
        local.setdefault(scope_id, {}).setdefault(var_name, []).append((typed_arms[0].entity_id, g))
    units_by_scope = {u.unit_scope: u for u in builder.units()}
    for unit in builder.units():
        if unit.parent_scope is not None and unit.proc_entity_id is not None:
            g = builder.node_guard(unit.unit_node_id)
            local.setdefault(unit.parent_scope, {}).setdefault(unit.name, []).append(
                (unit.proc_entity_id, g)
            )
            for ent in unit.entries:
                local.setdefault(unit.parent_scope, {}).setdefault(ent.name, []).append(
                    (ent.proc_entity_id, arena.and_(g, ent.guard))
                )
            # A separate module procedure (F2018 15.6.2.5) is a module procedure
            # of its ancestor MODULE even though its body lives in a SUBMODULE
            # (C.9.4: "accessible by use association even if it is defined in a
            # submodule").  Its interface body was declared in the module's
            # specification part, so its NAME must be a local entity of that
            # module for the module's exports to carry it — exactly as a module
            # procedure whose body IS in the module does above.  Without this the
            # ancestor module exported only its interface body (skipped as an
            # external iface proc), so `USE m, ONLY: name` reported the name as
            # PRIVATE or missing.  The ancestor is the PARENT submodule's
            # ancestor when there is one (its own `enclosing_module_name` only
            # names the immediate module), so a submodule-of-submodule body still
            # reaches the top module.  Publicity still filters in the module's
            # export build (a non-public specific stays private); this only adds
            # the name to the module's own view of its local entities.
            if (unit.is_module_procedure and unit.parent_scope.kind is ScopeKind.SUBMODULE):
                parent_u = units_by_scope.get(unit.parent_scope)
                anc_name = (
                    parent_u.ancestor_module_name
                    if parent_u is not None and parent_u.ancestor_module_name
                    else unit.enclosing_module_name
                )
                if anc_name:
                    for mod_scope in builder.module_scopes_by_name(anc_name):
                        local.setdefault(mod_scope, {}).setdefault(unit.name, []).append(
                            (unit.proc_entity_id, g)
                        )
                        for ent in unit.entries:
                            local.setdefault(mod_scope, {}).setdefault(ent.name, []).append(
                                (ent.proc_entity_id, arena.and_(g, ent.guard))
                            )
        elif unit.parent_scope is None and unit.proc_entity_id is not None:
            g = builder.node_guard(unit.unit_node_id)
            res_shadow = (
                unit.unit_kind == "Function"
                and (unit.result_name or unit.name).lower() == unit.name.lower()
            )
            if not res_shadow and unit.name not in local.get(unit.unit_scope, {}):
                local.setdefault(unit.unit_scope, {}).setdefault(unit.name, []).append(
                    (unit.proc_entity_id, g)
                )
    for dt in builder.derived_types():
        local.setdefault(dt.scope_id, {}).setdefault(dt.name, []).append((dt.entity_id, dt.guard))
    decls_by_key = builder.scope_decls_by_key()
    for cp in builder.cray_pointers():
        if cp.pointer_name not in local.get(cp.scope_id, {}):
            cp_arms = decls_by_key.get((cp.scope_id, cp.pointer_name), ())
            if cp_arms:
                local.setdefault(cp.scope_id, {}).setdefault(cp.pointer_name, []).append(
                    (cp_arms[0].entity_id, cp.guard)
                )
    return local


def _observed_build_guard(builder: SemanticBuilder, unit: CollectedUnitRecord) -> GuardID:
    """Return the union of the provider's observed configurations, not the full domain."""
    program = builder.source_programs()[unit.program_index]
    return builder.guard_arena().or_(*(
        builder.remap_guard(candidate.selector_guard, unit.program_index)
        for source in program.files
        for event in source.events
        if isinstance(event.payload, SourceMacroEnvironmentEvent)
        for candidate in event.payload.candidate_sets
    ))


def _collect_called_names(builder: SemanticBuilder, unit: CollectedUnitRecord) -> set[str]:
    names: set[str] = set()
    visited: set[object] = set()

    def walk(item: object) -> None:
        if isinstance(item, SourceChild):
            nid = item.node_id
            if nid in visited or not builder.has_source_node(nid):
                return
            visited.add(nid)
            node = builder.source_node(nid)
            tag = node.node_id.structural_path[1] if len(node.node_id.structural_path) > 1 else ""
            if tag in ("Call", "FunctionCall"):
                nm = source_scalar_str(node, "name").strip().lower()
                if nm:
                    names.add(nm)
            for fld in node.fields:
                for sub in fld.items:
                    walk(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    walk(sub)
        elif isinstance(item, SourceUnitBodySyntax):
            for bi in item.source_order:
                walk(bi.child)
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                walk(sub)

    unit_node = builder.source_node(unit.unit_node_id)
    walk(source_single_field(unit_node, "unit_body"))
    return names


def _tarjan_scc(
    nodes: list[ScopeID],
    edges: dict[ScopeID, set[ScopeID]],
) -> tuple[tuple[ScopeID, ...], frozenset[ScopeID]]:
    """Return (callee-before-caller topo order, recursive/mutually-recursive ScopeIDs)."""
    index_counter = 0
    indices: dict[ScopeID, int] = {}
    lowlink: dict[ScopeID, int] = {}
    stack: list[ScopeID] = []
    on_stack: set[ScopeID] = set()
    sccs: list[list[ScopeID]] = []

    def strongconnect(v: ScopeID) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in edges.get(v, ()):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: list[ScopeID] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for n in nodes:
        if n not in indices:
            strongconnect(n)

    topo: list[ScopeID] = []
    rec: set[ScopeID] = set()
    for comp in sccs:
        for s in comp:
            topo.append(s)
            if len(comp) > 1 or s in edges.get(s, ()):
                rec.add(s)
    return tuple(topo), frozenset(rec)


class AssociationClosurePass(Pass):
    """Close MODULE/SUBMODULE/USE/host/BLOCK/IMPORT associations before semantic solving."""

    name = "association-closure"
    description = "Compute entity association closure for collected scopes"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "declarations_collected"}
    produces = {"associations_closed"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "association-closure missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena = builder.guard_arena()
        intrinsic_specs = build_intrinsic_module_specs()

        modules_by_name: dict[str, list[CollectedUnitRecord]] = {}
        submodules_by_key: dict[tuple[str, str, str], CollectedUnitRecord] = {}
        units_by_scope: dict[ScopeID, CollectedUnitRecord] = {}
        for u in builder.units():
            units_by_scope[u.unit_scope] = u
            if u.unit_kind == "Module":
                modules_by_name.setdefault(u.name, []).append(u)
            elif u.unit_kind == "Submodule":
                submodules_by_key[(u.ancestor_module_name, u.parent_submodule_name, u.name)] = u

        # Phase 3a: resolve SUBMODULE parent links early so DAG includes them
        for u in builder.units():
            if u.unit_kind != "Submodule":
                continue
            parent_rec: CollectedUnitRecord | None = None
            if u.parent_submodule_name:
                # Search submodule matching ancestor + parent_submodule_name
                for (anc, _ps, sname), cand in submodules_by_key.items():
                    if anc == u.ancestor_module_name and sname == u.parent_submodule_name:
                        parent_rec = cand
                        break
            else:
                mods = modules_by_name.get(u.ancestor_module_name, ())
                parent_rec = mods[0] if mods else None
            if parent_rec is None:
                err = builder.mark_unsupported(
                    CellKey(u.unit_node_id, "R3", "submodule_parent"),
                    "R3",
                    f"unresolved parent for SUBMODULE ({u.ancestor_module_name}) {u.name}",
                    u.unit_node_id,
                ).error
                dc.error("E_UNSUP", str(err))
            else:
                builder.set_submodule_parent(u.unit_scope, parent_rec.unit_scope)

        # Phase 1: resolve USE statements & build MODULE/SUBMODULE DAG
        resolved_uses: dict[
            ScopeID,
            list[tuple[CollectedUseRecord, list[CollectedUnitRecord], dict[str, IntrinsicModuleEntitySpec] | None]],
        ] = {}
        mod_adj: dict[ScopeID, set[ScopeID]] = {}
        mod_indegree: dict[ScopeID, int] = {}
        module_deps: dict[ScopeID, list[ScopeID]] = {}
        mod_scopes = [u.unit_scope for u in builder.units() if u.unit_kind in ("Module", "Submodule")]
        for ms in mod_scopes:
            mod_adj[ms] = set()
            mod_indegree[ms] = 0

        for u in builder.units():
            if u.unit_kind == "Submodule":
                ps = builder.parent_scope_of(u.unit_scope)
                if ps is not None and ps in mod_adj and u.unit_scope not in mod_adj[ps]:
                    mod_adj[ps].add(u.unit_scope)
                    mod_indegree[u.unit_scope] += 1

        for use_rec in builder.all_use_records():
            mod_low = use_rec.module_name.lower()
            mod_upper = use_rec.module_name.upper()
            nature = use_rec.module_nature
            user_mods: list[CollectedUnitRecord] = []
            intr_mod: dict[str, IntrinsicModuleEntitySpec] | None = None
            if nature == "INTRINSIC":
                intr_mod = intrinsic_specs.get(mod_upper)
            elif nature == "NON_INTRINSIC":
                user_mods = modules_by_name.get(mod_low, [])
            else:
                user_mods = modules_by_name.get(mod_low, [])
                if not user_mods:
                    intr_mod = intrinsic_specs.get(mod_upper)
            if len(user_mods) > 1:
                # Independent targets may each produce their own name.mod.
                # Keep every guarded provider in the consumer's namespace.
                module_dir = builder.file_compile_options(use_rec.scope_id.file_id).module_dir
                if module_dir:
                    local = [
                        mod for mod in user_mods
                        if builder.file_compile_options(mod.unit_scope.file_id).module_dir == module_dir
                    ]
                    if local:
                        user_mods = local
            if not user_mods and intr_mod is None:
                if use_rec.guard == arena.true():
                    err = builder.mark_unsupported(
                        CellKey(use_rec.node_id, "R3", "use_missing"),
                        "R3",
                        f"unresolved module '{use_rec.module_name}'",
                        use_rec.node_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                else:
                    builder.add_invalid_subdomain(
                        InvalidSubdomainRecord(
                            guard=use_rec.guard,
                            node_id=use_rec.node_id,
                            scope_id=use_rec.scope_id,
                            status=ConfigDomainStatus.INPUT_MISSING,
                            reason=f"unresolved module '{use_rec.module_name}'",
                            candidate_entities=(),
                        )
                    )
                    dc.warning("W_UNSUP", f"[R3] unresolved guarded module '{use_rec.module_name}'")
                continue
            resolved_uses.setdefault(use_rec.scope_id, []).append((use_rec, user_mods, intr_mod))
            for prov in user_mods:
                module_deps.setdefault(use_rec.scope_id, []).append(prov.unit_scope)
                if use_rec.scope_id in mod_indegree and prov.unit_scope in mod_adj:
                    if use_rec.scope_id not in mod_adj[prov.unit_scope]:
                        mod_adj[prov.unit_scope].add(use_rec.scope_id)
                        mod_indegree[use_rec.scope_id] += 1

        q: deque[ScopeID] = deque(s for s, deg in mod_indegree.items() if deg == 0)
        topo_mods: list[ScopeID] = []
        while q:
            cur = q.popleft()
            topo_mods.append(cur)
            for nxt in mod_adj.get(cur, ()):
                mod_indegree[nxt] -= 1
                if mod_indegree[nxt] == 0:
                    q.append(nxt)
        if len(topo_mods) < len(mod_scopes):
            cyclic = [units_by_scope[s].name for s in mod_scopes if s not in set(topo_mods)]
            first_s = next(s for s in mod_scopes if s not in set(topo_mods))
            cerr = builder.mark_conflict(
                CellKey(units_by_scope[first_s].unit_node_id, "R3", "use_cycle"),
                f"circular MODULE USE dependency involving {', '.join(cyclic)}",
                node_id=units_by_scope[first_s].unit_node_id,
            ).error
            dc.error("E_CONFLICT", str(cerr))

        builder.set_module_topo_order(topo_mods)

        # Phase 2: Local entities, USE closure, and ModuleExportTable
        local_entities = _collect_local_entity_map(builder, arena)
        module_exports: dict[ScopeID, dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]]] = {}
        module_generic_exports: dict[ScopeID, dict[str, tuple[tuple[Any, GuardID], ...]]] = {}
        module_iface_proc_exports: dict[ScopeID, dict[str, tuple[tuple[CollectedInterfaceRecord, GuardID], ...]]] = {}
        use_visible: dict[ScopeID, dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]]] = {}
        use_ambiguous: dict[ScopeID, dict[str, GuardID]] = {}

        def _register_iface_proc_import(
            scope_id: ScopeID,
            ep_irec: CollectedInterfaceRecord,
            orig_name: str,
            loc_name: str,
            g_eff: GuardID,
        ) -> None:
            if loc_name == orig_name:
                builder.register_generic_use(scope_id, "*", ep_irec, g_eff)
                return
            renamed_entries = tuple(
                replace(ep, proc_name=loc_name) if ep.proc_name == orig_name else ep
                for ep in ep_irec.entries
            )
            renamed_irec = replace(ep_irec, procedures=(loc_name,), entries=renamed_entries)
            builder.register_generic_use(scope_id, "*", renamed_irec, g_eff)

        def _close_scope_uses(scope_id: ScopeID) -> None:
            raw_entries: dict[str, dict[EntityID, tuple[GuardID, tuple[EntityID, ...]]]] = {}
            for use_rec, user_mods, intr_mod in resolved_uses.get(scope_id, ()):
                g_use = use_rec.guard
                if intr_mod is not None:
                    if use_rec.only_flag:
                        for loc_name, orig_name in use_rec.rename_pairs:
                            spec = intr_mod.get(orig_name)
                            if spec is None:
                                cerr = builder.mark_unsupported(
                                    CellKey(use_rec.node_id, "R3", f"use_{orig_name}"),
                                    "R3",
                                    f"entity '{orig_name}' not found in intrinsic module '{use_rec.module_name}'",
                                    use_rec.node_id,
                                ).error
                                dc.error("E_UNSUP", str(cerr))
                                continue
                            builder.register_intrinsic_module_entity(spec)
                            prev = raw_entries.setdefault(loc_name, {}).get(spec.entity_id)
                            raw_entries[loc_name][spec.entity_id] = (
                                arena.or_(prev[0], g_use) if prev else g_use,
                                (spec.entity_id,),
                            )
                    else:
                        rename_map: dict[str, list[str]] = {}
                        for loc_name, orig_name in use_rec.rename_pairs:
                            rename_map.setdefault(orig_name, []).append(loc_name)
                        for orig_name, spec in intr_mod.items():
                            builder.register_intrinsic_module_entity(spec)
                            targets = rename_map.get(orig_name, [orig_name])
                            for loc_name in targets:
                                prev = raw_entries.setdefault(loc_name, {}).get(spec.entity_id)
                                raw_entries[loc_name][spec.entity_id] = (
                                    arena.or_(prev[0], g_use) if prev else g_use,
                                    (spec.entity_id,),
                                )
                    continue

                for prov in user_mods:
                    g_prov = arena.and_(g_use, builder.node_guard(prov.unit_node_id))
                    if arena.satisfiable(g_prov) is Proof.NO:
                        continue
                    exports = module_exports.get(prov.unit_scope, {})
                    prov_generics: dict[str, tuple[tuple[Any, GuardID], ...]]
                    if prov.unit_scope in module_generic_exports:
                        prov_generics = module_generic_exports[prov.unit_scope]
                    else:
                        pg_fallback: dict[str, list[tuple[Any, GuardID]]] = {}
                        for irec in builder.interfaces_in_scope(prov.unit_scope):
                            gk = irec.generic_name or "*"
                            pg_fallback.setdefault(gk, []).append((irec, irec.guard))
                        prov_generics = {k: tuple(v) for k, v in pg_fallback.items()}
                    prov_iface_procs: dict[str, tuple[tuple[CollectedInterfaceRecord, GuardID], ...]]
                    if prov.unit_scope in module_iface_proc_exports:
                        prov_iface_procs = module_iface_proc_exports[prov.unit_scope]
                    else:
                        pip_fallback: dict[str, list[tuple[CollectedInterfaceRecord, GuardID]]] = {}
                        for irec in builder.interfaces_in_scope(prov.unit_scope):
                            if irec.generic_name:
                                continue
                            for ep in irec.entries:
                                if ep.is_module_procedure:
                                    continue
                                single_irec = replace(
                                    irec, generic_name="", procedures=(ep.proc_name,),
                                    module_procedures=(), entries=(ep,),
                                )
                                pip_fallback.setdefault(ep.proc_name, []).append((single_irec, irec.guard))
                        prov_iface_procs = {k: tuple(v) for k, v in pip_fallback.items()}
                    if use_rec.only_flag:
                        for loc_name, orig_name in use_rec.rename_pairs:
                            cands = exports.get(orig_name, ())
                            matched = False
                            for eid, g_exp, path in cands:
                                g_eff = arena.and_(g_prov, g_exp)
                                if arena.satisfiable(g_eff) is not Proof.NO:
                                    matched = True
                                    prev = raw_entries.setdefault(loc_name, {}).get(eid)
                                    raw_entries[loc_name][eid] = (
                                        arena.or_(prev[0], g_eff) if prev else g_eff,
                                        path,
                                    )
                            if orig_name != "*" and orig_name in prov_generics:
                                for irec, g_exp in prov_generics[orig_name]:
                                    g_eff = arena.and_(g_prov, g_exp)
                                    if arena.satisfiable(g_eff) is not Proof.NO:
                                        matched = True
                                        builder.register_generic_use(scope_id, loc_name, irec, g_eff)
                            if orig_name != "*" and orig_name in prov_iface_procs:
                                for ep_irec, g_exp in prov_iface_procs[orig_name]:
                                    g_eff = arena.and_(g_prov, g_exp)
                                    if arena.satisfiable(g_eff) is not Proof.NO:
                                        matched = True
                                        _register_iface_proc_import(scope_id, ep_irec, orig_name, loc_name, g_eff)
                            if not matched:
                                cerr = builder.mark_conflict(
                                    CellKey(use_rec.node_id, "R3", f"use_priv_{orig_name}"),
                                    f"'{orig_name}' is PRIVATE or missing in MODULE '{prov.name}'",
                                    node_id=use_rec.node_id,
                                ).error
                                dc.error("E_CONFLICT", str(cerr))
                            elif g_use != arena.true():
                                # A guarded ONLY list requires the named export
                                # whenever this provider and the USE are active.
                                # The two files can have independent macro epochs.
                                exported = arena.or_(
                                    *(g for _, g, _ in cands),
                                    *(g for _, g in prov_generics.get(orig_name, ())),
                                    *(g for _, g in prov_iface_procs.get(orig_name, ())),
                                )
                                missing = arena.and_(g_prov, arena.not_(exported))
                                if arena.satisfiable(missing) is not Proof.NO:
                                    builder.add_invalid_subdomain(InvalidSubdomainRecord(
                                        guard=missing, node_id=use_rec.node_id, scope_id=scope_id,
                                        status=ConfigDomainStatus.SOURCE_INVALID,
                                        reason=f"ONLY name '{orig_name}' unavailable in MODULE '{prov.name}'",
                                        candidate_entities=tuple(eid for eid, _, _ in cands),
                                    ))
                    else:
                        rename_map = {}
                        for loc_name, orig_name in use_rec.rename_pairs:
                            rename_map.setdefault(orig_name, []).append(loc_name)
                        for orig_name, loc_list in rename_map.items():
                            cands = exports.get(orig_name, ())
                            has_exp = any(
                                arena.satisfiable(arena.and_(g_prov, g_exp)) is not Proof.NO
                                for _, g_exp, _ in cands
                            )
                            has_gen = orig_name != "*" and any(
                                arena.satisfiable(arena.and_(g_prov, g_exp)) is not Proof.NO
                                for _ir, g_exp in prov_generics.get(orig_name, ())
                            )
                            has_iface_p = orig_name != "*" and any(
                                arena.satisfiable(arena.and_(g_prov, g_exp)) is not Proof.NO
                                for _ir, g_exp in prov_iface_procs.get(orig_name, ())
                            )
                            if not has_exp and not has_gen and not has_iface_p:
                                cerr = builder.mark_conflict(
                                    CellKey(use_rec.node_id, "R3", f"use_priv_{orig_name}"),
                                    f"'{orig_name}' is PRIVATE or missing in MODULE '{prov.name}'",
                                    node_id=use_rec.node_id,
                                ).error
                                dc.error("E_CONFLICT", str(cerr))
                        for gname_orig, g_items in prov_generics.items():
                            if gname_orig == "*":
                                continue
                            for loc_name in rename_map.get(gname_orig, [gname_orig]):
                                for irec, g_exp in g_items:
                                    g_eff = arena.and_(g_prov, g_exp)
                                    if arena.satisfiable(g_eff) is not Proof.NO:
                                        builder.register_generic_use(scope_id, loc_name, irec, g_eff)
                        for ep_name, ep_items in prov_iface_procs.items():
                            for loc_name in rename_map.get(ep_name, [ep_name]):
                                for ep_irec, g_exp in ep_items:
                                    g_eff = arena.and_(g_prov, g_exp)
                                    if arena.satisfiable(g_eff) is not Proof.NO:
                                        _register_iface_proc_import(scope_id, ep_irec, ep_name, loc_name, g_eff)
                        for orig_name, cands in exports.items():
                            targets = rename_map.get(orig_name, [orig_name])
                            for loc_name in targets:
                                for eid, g_exp, path in cands:
                                    g_eff = arena.and_(g_prov, g_exp)
                                    if arena.satisfiable(g_eff) is not Proof.NO:
                                        prev = raw_entries.setdefault(loc_name, {}).get(eid)
                                        raw_entries[loc_name][eid] = (
                                            arena.or_(prev[0], g_eff) if prev else g_eff,
                                            path,
                                        )

            vis_map: dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]] = {}
            amb_map: dict[str, GuardID] = {}
            for loc_name, by_eid in raw_entries.items():
                items = [(eid, g, path) for eid, (g, path) in by_eid.items()]
                vis_map[loc_name] = tuple(items)
                if len(items) > 1:
                    amb_parts: list[GuardID] = []
                    for i in range(len(items)):
                        for j in range(i + 1, len(items)):
                            inter = arena.and_(items[i][1], items[j][1])
                            if arena.satisfiable(inter) is not Proof.NO:
                                amb_parts.append(inter)
                    if amb_parts:
                        amb_map[loc_name] = arena.or_(*amb_parts)
            use_visible[scope_id] = vis_map
            if amb_map:
                use_ambiguous[scope_id] = amb_map

        # Process MODULEs in topological order
        for mod_scope in topo_mods:
            u = units_by_scope[mod_scope]
            if u.unit_kind != "Module":
                continue
            _close_scope_uses(mod_scope)
            # A declaration conflicting with a USE name is invalid in the
            # overlap, not a second export for clients of this module. Keep
            # the conflict visible if any observed build can reach it.
            observed = None
            for name, entries in local_entities.get(mod_scope, {}).items():
                imports = use_visible.get(mod_scope, {}).get(name, ())
                if not imports:
                    continue
                for index, (eid, guard) in enumerate(entries):
                    if eid.kind is not EntityKind.DATA:
                        continue
                    for imported, use_guard, _ in imports:
                        if imported == eid or arena.disjoint(guard, use_guard) is Proof.YES:
                            continue
                        if observed is None:
                            observed = _observed_build_guard(builder, u)
                        overlap = arena.and_(guard, use_guard)
                        if (arena.satisfiable(observed) is not Proof.YES
                                or arena.disjoint(observed, overlap) is not Proof.YES):
                            continue
                        builder.add_invalid_subdomain(InvalidSubdomainRecord(
                            guard=overlap, node_id=eid.declaration_node, scope_id=mod_scope,
                            status=ConfigDomainStatus.SOURCE_INVALID,
                            reason=f"local declaration of '{name}' conflicts with USE association",
                            candidate_entities=(eid, imported),
                        ))
                        guard = arena.and_(guard, arena.not_(use_guard))
                        entries[index] = (eid, guard)
            mod_guard = builder.node_guard(u.unit_node_id)
            acc_recs = builder.accessibility_records(mod_scope)
            def_priv_list = [r.guard for r in acc_recs if not r.names and r.access == "PRIVATE"]
            def_pub_list = [r.guard for r in acc_recs if not r.names and r.access == "PUBLIC"]
            g_def_priv = arena.or_(*def_priv_list) if def_priv_list else arena.false()
            g_def_pub = arena.or_(*def_pub_list) if def_pub_list else arena.false()
            if arena.satisfiable(arena.and_(g_def_priv, g_def_pub)) is not Proof.NO:
                cerr = builder.mark_conflict(
                    CellKey(u.unit_node_id, "R3", "default_vis"),
                    f"conflicting default PUBLIC/PRIVATE statements in MODULE '{u.name}'",
                    node_id=u.unit_node_id,
                ).error
                dc.error("E_CONFLICT", str(cerr))
            exp_pub: dict[str, list[GuardID]] = {}
            exp_priv: dict[str, list[GuardID]] = {}
            for r in acc_recs:
                for nm in r.names:
                    (exp_pub if r.access == "PUBLIC" else exp_priv).setdefault(nm, []).append(r.guard)

            all_names = set(local_entities.get(mod_scope, ())) | set(use_visible.get(mod_scope, ()))
            exports: dict[str, tuple[tuple[EntityID, GuardID, tuple[EntityID, ...]], ...]] = {}
            for nm in all_names:
                g_ep = arena.or_(*exp_pub[nm]) if nm in exp_pub else arena.false()
                g_ex = arena.or_(*exp_priv[nm]) if nm in exp_priv else arena.false()
                if arena.satisfiable(arena.and_(g_ep, g_ex)) is not Proof.NO:
                    cerr = builder.mark_conflict(
                        CellKey(u.unit_node_id, "R3", f"vis_{nm}"),
                        f"conflicting PUBLIC and PRIVATE specifications for '{nm}' in MODULE '{u.name}'",
                        node_id=u.unit_node_id,
                    ).error
                    dc.error("E_CONFLICT", str(cerr))
                g_pub = arena.or_(
                    g_ep,
                    arena.and_(arena.not_(g_def_priv), arena.not_(g_ex)),
                )
                g_pub = arena.and_(mod_guard, g_pub)
                if arena.satisfiable(g_pub) is Proof.NO:
                    continue
                ent_list: list[tuple[EntityID, GuardID, tuple[EntityID, ...]]] = []
                for eid, g_loc in local_entities.get(mod_scope, {}).get(nm, ()):
                    ge = arena.and_(g_loc, g_pub)
                    if arena.satisfiable(ge) is not Proof.NO:
                        ent_list.append((eid, ge, (eid,)))
                for eid, g_u, path in use_visible.get(mod_scope, {}).get(nm, ()):
                    ge = arena.and_(g_u, g_pub)
                    if arena.satisfiable(ge) is not Proof.NO:
                        ent_list.append((eid, ge, path))
                if ent_list:
                    exports[nm] = tuple(ent_list)
            module_exports[mod_scope] = exports
            gen_cands: dict[str, list[tuple[Any, GuardID]]] = {}
            for irec in builder.interfaces_in_scope(mod_scope):
                gk = irec.generic_name or "*"
                gen_cands.setdefault(gk, []).append((irec, irec.guard))
            for gk, g_list in builder.generic_uses_in_scope(mod_scope).items():
                for irec, g_u in g_list:
                    gen_cands.setdefault(gk, []).append((irec, g_u))
            gen_exports: dict[str, tuple[tuple[Any, GuardID], ...]] = {}
            for gk, raw_g_items in gen_cands.items():
                if gk == "*":
                    g_pub = arena.and_(mod_guard, arena.not_(g_def_priv))
                else:
                    g_ep = arena.or_(*exp_pub[gk]) if gk in exp_pub else arena.false()
                    g_ex = arena.or_(*exp_priv[gk]) if gk in exp_priv else arena.false()
                    g_pub = arena.and_(
                        mod_guard,
                        arena.or_(g_ep, arena.and_(arena.not_(g_def_priv), arena.not_(g_ex))),
                    )
                if arena.satisfiable(g_pub) is Proof.NO:
                    continue
                kept_g: list[tuple[Any, GuardID]] = []
                for irec, ig in raw_g_items:
                    ge = arena.and_(ig, g_pub)
                    if arena.satisfiable(ge) is not Proof.NO:
                        kept_g.append((irec, ge))
                if kept_g:
                    gen_exports[gk] = tuple(kept_g)
            module_generic_exports[mod_scope] = gen_exports
            iface_proc_exports: dict[str, tuple[tuple[CollectedInterfaceRecord, GuardID], ...]] = {}
            raw_iface_procs: list[tuple[CollectedInterfaceRecord, GuardID]] = [
                (irec, irec.guard)
                for irec in builder.interfaces_in_scope(mod_scope)
                if not irec.generic_name
            ]
            for irec, g_u in builder.generic_uses_in_scope(mod_scope).get("*", ()):
                if not irec.generic_name:
                    raw_iface_procs.append((irec, g_u))
            iface_proc_buckets: dict[str, list[tuple[CollectedInterfaceRecord, GuardID]]] = {}
            for irec, ig in raw_iface_procs:
                for ep in irec.entries:
                    if ep.is_module_procedure:
                        continue
                    ep_name = ep.proc_name
                    g_ep = arena.or_(*exp_pub[ep_name]) if ep_name in exp_pub else arena.false()
                    g_ex = arena.or_(*exp_priv[ep_name]) if ep_name in exp_priv else arena.false()
                    g_pub_ep = arena.and_(
                        mod_guard,
                        arena.or_(g_ep, arena.and_(arena.not_(g_def_priv), arena.not_(g_ex))),
                    )
                    ge = arena.and_(ig, ep.guard, g_pub_ep)
                    if arena.satisfiable(ge) is not Proof.NO:
                        single_irec = replace(
                            irec, generic_name="", procedures=(ep_name,),
                            module_procedures=(), entries=(ep,),
                        )
                        iface_proc_buckets.setdefault(ep_name, []).append((single_irec, ge))
            for ep_name, ep_list in iface_proc_buckets.items():
                iface_proc_exports[ep_name] = tuple(ep_list)
            module_iface_proc_exports[mod_scope] = iface_proc_exports

        # Close USE for all non-module scopes (units + blocks)
        mod_set = {s for s in topo_mods if units_by_scope[s].unit_kind == "Module"}
        for u in builder.units():
            if u.unit_scope not in mod_set:
                _close_scope_uses(u.unit_scope)
        for blk in builder.blocks():
            _close_scope_uses(blk.block_scope)

        # Phase 4: internal CONTAINS call graph & Tarjan SCCs
        children_by_host: dict[ScopeID, list[CollectedUnitRecord]] = {}
        for u in builder.units():
            if u.is_internal_procedure and u.parent_scope is not None:
                children_by_host.setdefault(u.parent_scope, []).append(u)
        for host_scope, children in children_by_host.items():
            by_name = {c.name: c.unit_scope for c in children}
            nodes = [c.unit_scope for c in children]
            edges: dict[ScopeID, set[ScopeID]] = {s: set() for s in nodes}
            for c in children:
                for called in _collect_called_names(builder, c):
                    if called in by_name:
                        edges[c.unit_scope].add(by_name[called])
            topo, rec_set = _tarjan_scc(nodes, edges)
            builder.set_internal_proc_scc_info(host_scope, topo, rec_set)

        builder.set_association_tables(
            local_entities=local_entities,
            module_exports=module_exports,
            use_visible=use_visible,
            use_ambiguous=use_ambiguous,
            module_deps={k: tuple(dict.fromkeys(v)) for k, v in module_deps.items()},
        )
        ctx.associations_closed = builder.issue_stage_token("association-closure", self.name)
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)
