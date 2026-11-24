"""Post-seal PROGRAM translation-unit lowering from BoundProgram into CppTranslationUnit."""

from __future__ import annotations

from pathlib import Path

from src.abi.calling import param_void_ptr_name
from src.cpp_ir.emitter import emit_fwd_decl
from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType
from src.cpp_ir.nodes import (
    CppExternBlock,
    CppFunction,
    CppGlobalVar,
    CppStatement,
    CppStructDef,
    CppStructMember,
    CppTranslationUnit,
    CppVarDecl,
)
from src.cpp_ir.validation import validate_translation_unit
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena
from src.hir.semantic_builder import source_scalar_str, source_single_field
from src.hir.semantic_values import DerivedTypeExpr, EntityID, EntityKind, FileID, NodeID, OperationID, Role, ScalarConstValue, ScopeKind
from src.hir.semantic_plans import CallPlan, Initializer, LinkageKind, NoShape, ShapeSpec, TypeLayout
from src.hir.source_model import (
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from src.lowering.bound_array import decl_cpp_type, type_expr_to_cpp
from src.lowering.bound_context import EmissionContext
from src.lowering.bound_expr import lower_bound_expr, lower_scalar_const_value
from src.lowering.bound_proc import lower_bound_internal_lambdas, lower_bound_procedure
from src.lowering.bound_stmt import (
    BoundLoweringState,
    lower_bound_body_item,
    lower_bound_implicit_decls,
)


def lower_bound_program(
    emit_ctx: EmissionContext,
    *,
    int_width: int,
    real_width: int,
) -> list[CppTranslationUnit]:
    """Lower all root PROGRAM units in a sealed BoundProgram into CppTranslationUnits."""
    program = emit_ctx.bound_program
    arena = GuardArena.from_snapshot(program.guard_domain)
    by_file: dict[FileID, list[NodeID]] = {}
    for root_node in program.root_nodes():
        by_file.setdefault(root_node.node_id.origin.file_id, []).append(root_node.node_id)

    units: list[CppTranslationUnit] = []
    for file_id, root_ids in by_file.items():
        source_path = program.source_path(file_id)
        functions: list[CppFunction] = []
        global_vars: list[CppGlobalVar] = []
        has_module_unit = False
        for root_id in root_ids:
            emitted_entities: set[EntityID] = set()
            bnode = program.node(root_id)
            emit_ctx.emitted_nodes.add(root_id)
            emit_ctx.node_position = root_id
            unit_tag = bnode.node_id.structural_path[1] if len(bnode.node_id.structural_path) > 1 else ""
            if unit_tag in ("Module", "Submodule"):
                has_module_unit = True
                unit_syntax = bnode.syntax.source
                mod_name = source_scalar_str(unit_syntax, "name", "").lower()
                mod_state = BoundLoweringState(unit_name=mod_name, is_function=False)
                mod_body = source_single_field(unit_syntax, "unit_body")
                if isinstance(mod_body, SourceUnitBodySyntax):
                    for body_item in mod_body.source_order:
                        if body_item.phase is SourceUnitBodyPhase.SPECIFICATION:
                            mod_stmts: list[CppStatement] = []
                            lower_bound_body_item(
                                program, arena, body_item.child,
                                int_width, real_width, emitted_entities, mod_stmts,
                                state=mod_state,
                            )
                            for ms in mod_stmts:
                                if isinstance(ms, CppVarDecl) and not ms.is_constexpr:
                                    gv_init = ms.init
                                    if not gv_init:
                                        if ms.init_expr is not None:
                                            rendered_init = ms.init_expr.render()
                                            if (
                                                isinstance(ms.type, CppArrayType)
                                                and not ms.init_is_scalar_fill
                                                and "{" in rendered_init
                                                and not rendered_init.startswith("{")
                                            ):
                                                gv_init = rendered_init[rendered_init.index("{"):]
                                            else:
                                                gv_init = rendered_init
                                        else:
                                            gv_init = "{}"
                                    global_vars.append(
                                        CppGlobalVar(
                                            name=ms.name,
                                            type=ms.type,
                                            is_extern=(unit_tag != "Submodule"),
                                            is_static=(unit_tag == "Submodule"),
                                            module_name="" if unit_tag == "Submodule" else mod_name,
                                            init=gv_init,
                                        )
                                    )
                continue
            proc = program.procedure_plan_for_node(root_id)
            if proc is not None:
                if proc.linkage is LinkageKind.INTERNAL:
                    continue
                functions.append(lower_bound_procedure(program, arena, root_id, proc,
                                                       int_width, real_width, source_path))
                if proc.entry_entities:
                    from src.hir.source_model import SourceChild
                    from src.hir.semantic_builder import source_field as _sf
                    for e_idx, e_item in enumerate(_sf(bnode.syntax.source, "entries")):
                        if not isinstance(e_item, SourceChild):
                            continue
                        ep = program.procedure_plan_for_node(e_item.node_id)
                        if ep is None:
                            continue
                        enode = program.node(e_item.node_id).syntax.source
                        ename = source_scalar_str(enode, "name").strip().lower()
                        functions.append(
                            lower_bound_procedure(
                                program, arena, root_id, proc,
                                int_width, real_width, source_path,
                                entry_plan=ep, entry_index=e_idx, entry_name=ename,
                            )
                        )
                continue
            unit_syntax = bnode.syntax.source
            unit_name = source_scalar_str(unit_syntax, "name", "main").lower()
            spec_stmts: list[CppStatement] = []
            exec_stmts: list[CppStatement] = []
            state = BoundLoweringState(unit_name=unit_name, is_function=False)

            body = source_single_field(unit_syntax, "unit_body")
            if isinstance(body, SourceUnitBodySyntax):
                for body_item in body.source_order:
                    if body_item.phase is SourceUnitBodyPhase.CONTAINED_UNIT:
                        continue
                    target = (
                        spec_stmts
                        if body_item.phase is SourceUnitBodyPhase.SPECIFICATION
                        else exec_stmts
                    )
                    lower_bound_body_item(
                        program,
                        arena,
                        body_item.child,
                        int_width,
                        real_width,
                        emitted_entities,
                        target,
                        state=state,
                    )
            else:
                for fname, target in (("specification", spec_stmts), ("execution", exec_stmts)):
                    fld_val = source_single_field(unit_syntax, fname)
                    lower_bound_body_item(
                        program,
                        arena,
                        fld_val,
                        int_width,
                        real_width,
                        emitted_entities,
                        target,
                        state=state,
                    )

            implicit_stmts = lower_bound_implicit_decls(
                program, root_id, int_width, real_width, emitted_entities
            )
            from src.lowering.bound_call import lower_bound_stmt_func_decl
            from src.lowering.bound_guards import guarded_statements
            stmt_funcs: list[CppStatement] = []
            for _, export in program.exports:
                if export.owner.owner_node != root_id:
                    continue
                for sf in program.stmt_func_plans_for_scope(export.owner):
                    stmt_funcs.extend(guarded_statements(program, arena, export.guard, [
                        (sf.guard, [lower_bound_stmt_func_decl(program, arena, sf, int_width, real_width)]),
                        (arena.and_(export.guard, arena.not_(sf.guard)), []),
                    ]))
            internal_lambdas = lower_bound_internal_lambdas(
                program, arena, root_id, int_width, real_width, source_path
            )
            functions.append(
                CppFunction(
                    name=unit_name,
                    return_type=CppFundamentalType(name="void", size=0),
                    params=[],
                    body=[*spec_stmts, *implicit_stmts, *stmt_funcs, *internal_lambdas, *exec_stmts],
                    early_decls=[],
                    is_program=True,
                    source_file=source_path,
                    source_unit=unit_name,
                )
            )
        file_layouts = [
            ly for ly in program.layouts
            if ly.type_id.defining_entity.kind is EntityKind.DERIVED_TYPE
            and ly.type_id.defining_entity.scope.file_id == file_id
        ]
        layout_by_tid = {ly.type_id: ly for ly in file_layouts}
        ordered_layouts: list[TypeLayout] = []
        visited_tids: set[object] = set()

        def _visit_layout(ly: TypeLayout) -> None:
            if ly.type_id in visited_tids:
                return
            visited_tids.add(ly.type_id)
            for m_gv in ly.members:
                if m_gv.cases:
                    comp_t = m_gv.cases[0].value.type.cases[0].value if m_gv.cases[0].value.type.cases else None
                    if isinstance(comp_t, DerivedTypeExpr) and comp_t.type_id in layout_by_tid:
                        _visit_layout(layout_by_tid[comp_t.type_id])
            ordered_layouts.append(ly)

        for ly in file_layouts:
            _visit_layout(ly)

        struct_defs: list[CppStructDef] = []
        for ly in ordered_layouts:
            def_eid = ly.type_id.defining_entity
            s_name = program.names_for(def_eid)[0].emitted_name
            mod_name_str = ""
            if def_eid.scope.kind is ScopeKind.MODULE:
                owner_node = program.node(def_eid.scope.owner_node)
                mod_name_str = source_scalar_str(owner_node.syntax.source, "name", "").lower()
            cpp_members: list[CppStructMember] = []
            for m_gv in ly.members:
                if not m_gv.cases:
                    continue
                comp = m_gv.cases[0].value
                comp_name = source_scalar_str(
                    program.node(comp.entity.declaration_node).syntax.source, "name"
                ).strip().lower()
                comp_t = comp.type.cases[0].value if comp.type.cases else None
                if comp_t is None:
                    continue
                comp_decls = program.entity(comp.entity).declarations
                comp_role = (
                    comp_decls[0].role.cases[0].value
                    if comp_decls and comp_decls[0].role.cases
                    else None
                )
                comp_shape = comp.shape.cases[0].value if comp.shape.cases else NoShape()
                m_cpp_type = decl_cpp_type(
                    comp_t, comp_shape, comp_role, int_width, real_width, program=program
                )
                init_str: str | None = None
                init_expr = None
                is_comp_alloc = bool(comp_role and comp_role.allocatable)
                is_comp_ptr = bool(comp_role and comp_role.pointer)
                if is_comp_alloc and isinstance(m_cpp_type, CppArrayType):
                    init_str = "{}"
                elif (
                    not is_comp_alloc
                    and not is_comp_ptr
                    and comp_decls
                    and comp_decls[0].initializer.cases
                ):
                    init_val = comp_decls[0].initializer.cases[0].value
                    if isinstance(init_val, Initializer) and init_val.source_nodes:
                        init_nid = init_val.source_nodes[0]
                        cval = program.expr_constant(init_nid)
                        if isinstance(cval, ScalarConstValue):
                            init_expr = lower_scalar_const_value(cval, comp_t, real_width)
                        else:
                            init_expr = lower_bound_expr(
                                program, init_nid, int_width, real_width
                            )
                cpp_members.append(
                    CppStructMember(
                        name=comp_name,
                        type=m_cpp_type,
                        init=init_str,
                        init_expr=init_expr,
                    )
                )
            struct_defs.append(
                CppStructDef(
                    name=s_name,
                    members=cpp_members,
                    module=mod_name_str,
                )
            )

        tu = CppTranslationUnit(
            source_path=source_path,
            header_name=f"{Path(source_path).stem}.h" if (has_module_unit or any(not fn.is_program for fn in functions) or bool(struct_defs)) else "",
            includes=[],
            cpp_includes=[],
            extern_c_blocks=[CppExternBlock(functions=functions)] if functions else [],
            global_vars=global_vars,
            common_blocks=[],
            forward_decls=[emit_fwd_decl(fn, param_void_ptr_name) for fn in functions if not fn.is_program],
            constructor_functions=[],
            struct_defs=struct_defs,
        )
        from src.lowering.bound_call import build_external_contract_fwd_decl
        from src.output_layout import assign_dirs
        source_paths = [Path(path).resolve() for _, path in program.file_paths if path]
        layout = assign_dirs(source_paths, None)
        dependency_ids = {dependency for _, export in program.exports
                          if export.owner.owner_node in root_ids
                          for dependency in export.header_dependencies}
        for dependency in sorted(dependency_ids, key=lambda item: repr(item.key)):
            dependency_path = Path(program.source_path(dependency)).resolve()
            directory = layout.get(dependency_path, "")
            header = (Path(directory) / f"{dependency_path.stem}.h").as_posix()
            if header not in tu.cpp_includes:
                tu.cpp_includes.append(header)
        for plan_id, operation in program.operations:
            if (not isinstance(operation, CallPlan) or not isinstance(plan_id.owner, OperationID)
                    or plan_id.owner.node_id.origin.file_id != file_id):
                continue
            declaration = build_external_contract_fwd_decl(program, operation, int_width, real_width)
            if declaration and declaration not in tu.cpp_forward_decls and declaration not in tu.forward_decls:
                tu.cpp_forward_decls.append(declaration)
        diags = validate_translation_unit(tu)
        if diags:
            raise ValueError("; ".join(d.message for d in diags))
        units.append(tu)
    return units
