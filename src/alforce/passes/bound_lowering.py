"""WP2.8 Pass: post-seal BoundProgram lowering orchestrator into CppIR."""

from __future__ import annotations

from pathlib import Path

from alforce.abi.gfortran_vtab import (
    ModuleSource,
    VtabTypeTarget,
    probe_vtab_binding_orders,
)
from alforce.abi.target import AbiTarget, DEFAULT_TARGET
from alforce.hir.bound_program import BoundProgram
from alforce.lowering.bound_context import EmissionContext, TemporaryAllocator
from alforce.lowering.bound_unit import lower_bound_program
from alforce.output_layout import assign_dirs
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


def _gfortran_vtab_orders(
    ctx: PassContext,
    program: BoundProgram,
    abi: AbiTarget,
) -> dict[tuple[str, str], tuple[str, ...]]:
    """Ask the reference gfortran compiler for each bound type's vtable order.

    The slot order of a type's type-bound procedures in a gfortran vtable is
    the vtype component order the reference compiler writes into its ``.mod``
    artifact.  It follows the compiler's internal treap of the type-bound
    symtree, whose priorities depend on the whole module's parse history, so
    it cannot be derived from the Fortran declaration; the reference
    compiler's own module artifact is the authority.
    """
    compiler = (program.fortran_compiler or ctx.fortran_compiler or "gfortran").lower()
    if "gfortran" not in compiler:
        return {}
    from alforce.hir.bound_program import (
        BoundProgramUnitSyntax,
        BoundUseStatementSyntax,
        MissingBoundRecord,
    )
    from alforce.hir.semantic_builder import source_scalar_str
    from alforce.hir.semantic_values import (
        EntityKind,
        FileID,
        ScopeKind,
        SourceFormatHint,
    )

    targets: dict[tuple[str, str], VtabTypeTarget] = {}
    for layout in program.layouts:
        def_eid = layout.type_id.defining_entity
        if def_eid.kind is not EntityKind.DERIVED_TYPE:
            continue
        if def_eid.scope.kind is not ScopeKind.MODULE:
            continue
        if not (layout.bindings or layout.binding_specs):
            continue
        mod_name = source_scalar_str(
            program.node(def_eid.scope.owner_node).syntax.source, "name", "",
        ).strip().lower()
        ft_name = source_scalar_str(
            program.node(layout.type_id.declaration_node).syntax.source, "name", "",
        ).strip().lower()
        if not mod_name or not ft_name:
            continue
        targets[(mod_name, ft_name)] = VtabTypeTarget(
            module=mod_name,
            type_name=ft_name,
            unique_name=abi.gfortran_vtab_unique_name(mod_name, ft_name),
        )
    if not targets:
        return {}

    file_modules: dict[FileID, list[str]] = {}
    module_file: dict[str, FileID] = {}
    for root in program.root_nodes():
        if not isinstance(root.syntax, BoundProgramUnitSyntax):
            continue
        tag = root.node_id.structural_path[1] if len(root.node_id.structural_path) > 1 else ""
        if tag != "Module":
            continue
        mod_name = source_scalar_str(root.syntax.source, "name", "").strip().lower()
        if not mod_name:
            continue
        fid = root.node_id.origin.file_id
        file_modules.setdefault(fid, []).append(mod_name)
        module_file.setdefault(mod_name, fid)

    file_uses: dict[FileID, set[str]] = {}
    for bnode in program.nodes:
        if not isinstance(bnode.syntax, BoundUseStatementSyntax):
            continue
        used = source_scalar_str(bnode.syntax.source, "module_name", "").strip().lower()
        if used:
            file_uses.setdefault(bnode.node_id.origin.file_id, set()).add(used)
    module_uses: dict[str, set[str]] = {}
    for fid, mods in file_modules.items():
        uses = file_uses.get(fid, set())
        for mod in mods:
            module_uses[mod] = uses

    sources: list[ModuleSource] = []
    for fid, mods in file_modules.items():
        try:
            path = program.source_path(fid)
        except MissingBoundRecord:
            continue
        if not path:
            continue
        opts = program.compile_options(fid)
        include_dirs = list(opts.include_dirs)
        if opts.module_dir and opts.module_dir not in include_dirs:
            include_dirs.append(opts.module_dir)
        sources.append(ModuleSource(
            modules=tuple(mods),
            path=path,
            compiler=opts.compiler or compiler,
            int_width=int(opts.int_width),
            real_width=int(opts.real_width),
            include_dirs=tuple(include_dirs),
            defines=tuple(opts.defines),
            fixed_format=(
                None if opts.source_format is SourceFormatHint.AUTO
                else opts.source_format is SourceFormatHint.FIXED
            ),
        ))
    return probe_vtab_binding_orders(
        abi, compiler, sources, module_uses, list(targets.values()),
    )


class BoundLoweringPass(Pass):
    """Lower sealed BoundProgram using EmissionContext into ctx._cpp_units."""

    name = "bound-lowering"
    description = "Lower sealed BoundProgram into CppTranslationUnits"
    input_type = dict
    output_type = dict
    requires = {"bound_program", "bound_validated", "abi_target", "f2cmod_file_headers"}
    produces = {"cpp_program", "_cpp_units", "_shared_headers", "_common_blocks"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        program: BoundProgram | None = ctx.bound_program
        if program is None or not ctx.bound_validated:
            ctx._cpp_units = []
            ctx.cpp_program = None
            dc.error("E_LOWER", "bound-lowering requires validated BoundProgram")
            return PassResult.failure(dc, partial_output=input_data)

        abi: AbiTarget = ctx.abi_target or DEFAULT_TARGET
        out_path = program.source_path(program.file_paths[0][0]) if program.file_paths else ""
        emit_ctx = EmissionContext(
            bound_program=program,
            abi_target=abi,
            output_file=out_path,
            node_position=None,
            temporary_allocator=TemporaryAllocator(),
            emitted_nodes=set(),
        )
        if ctx.generated_output_dirs is None:
            output_dirs = assign_dirs(
                (Path(path) for _, path in program.file_paths if path),
                ctx.tree_roots,
            )
        else:
            output_dirs = dict(ctx.generated_output_dirs)
            missing_paths = [
                Path(path)
                for _, path in program.file_paths
                if path and Path(path).resolve() not in output_dirs
            ]
            if missing_paths:
                if ctx.tree_roots:
                    extra = assign_dirs(missing_paths, ctx.tree_roots)
                else:
                    extra = assign_dirs(
                        (Path(path) for _, path in program.file_paths if path),
                        None,
                    )
                for k, v in extra.items():
                    output_dirs.setdefault(k, v)
        units = lower_bound_program(
            emit_ctx,
            int_width=int(ctx.int_width),
            real_width=int(ctx.real_width),
            output_dirs=output_dirs,
            f2cmod_headers=ctx.f2cmod_file_headers,
            allow_local_mpa=not (
                bool(ctx.mod_out_dir) or ctx.session_has_program_override is not None
            ),
            gfortran_vtab_orders=_gfortran_vtab_orders(ctx, program, abi),
            diagnostics=dc,
        )
        from alforce.cpp_ir.emitter import CppEmitter

        seen_cb: set[str] = set()
        unique_cbs = []
        for tu in units:
            for cb in tu.common_blocks:
                if cb.cpp_name not in seen_cb:
                    seen_cb.add(cb.cpp_name)
                    unique_cbs.append(cb)
        if unique_cbs:
            emitter = CppEmitter()
            ctx._shared_headers = {
                "common_blocks.h": emitter.emit_common_blocks_header(unique_cbs),
                "common_blocks.cpp": emitter.emit_common_blocks_source(unique_cbs),
            }
        else:
            ctx._shared_headers = {}
        ctx._common_blocks = unique_cbs
        ctx._cpp_units = units
        ctx.cpp_program = units
        valid_paths = frozenset(tu.source_path for tu in units if tu.source_path)
        if dc.has_errors:
            return PassResult.failure(
                dc,
                partial_output=input_data,
                published_outputs=self.produces if units else frozenset(),
                valid_files=valid_paths,
            )
        return PassResult.success(input_data, diagnostics=dc, valid_files=valid_paths)
