"""
EmitPass — CppIR → C++ source text emission.

Runs as the final pass in the pipeline, converting ``CppTranslationUnit``
nodes into ``.cpp``/``.h`` source text stored in ``ctx._emitted``.

Previously this logic lived outside the pipeline in step6 (now step6_transpile.py).
"""

from __future__ import annotations

from typing import Set
from alforce.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from alforce.cpp_ir.emitter import emit_translation_unit, emit_header, extract_line_map


class EmitPass(Pass):
    """Emit CppTranslationUnit nodes to C++ source text.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same dict (side effect: ctx._emitted populated)

    After this pass, ``ctx._emitted`` contains::

        {source_path: {"cpp": str, "h": str}}
    """

    name = "emit"
    description = "Emit CppIR → .cpp/.h source text"
    input_type = dict
    output_type = dict
    requires: Set[str] = {
        "_cpp_units",
        "mixed_build",
        "source_flag_ids_by_path",
        "external_module_file_ids",
        "f2cmod_file_headers",
    }
    produces: Set[str] = {"_emitted"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units = ctx._cpp_units
        emitted = {}
        file_id_by_source = dict(getattr(ctx, "source_flag_ids_by_path", None) or {})

        # Whether the conversion session (all units of this pipeline run,
        # i.e. the whole executable in the alforce test/build flow) converted
        # a PROGRAM unit.  This drives F2C_MIXED_BUILD per unit: a session
        # with a PROGRAM is a pure-C++ executable (plain C++ link, no Fortran
        # runtime) so no unit may take strong references to Fortran-runtime
        # symbols; a session without one keeps a native Fortran PROGRAM and is
        # linked with the Fortran runtime present.  The session-mode fact is
        # computed once by ModuleUsePass (ctx.mixed_build) from the converted
        # HIR units — the single authority, inverted here (a mixed session has
        # no converted PROGRAM).
        session_has_program = not ctx.mixed_build
        ext_fids = getattr(ctx, "external_module_file_ids", None) or frozenset()
        f2cmod_headers = getattr(ctx, "f2cmod_file_headers", None) or {}
        has_native_external_modules = any(fid not in f2cmod_headers for fid in ext_fids)

        for tu in cpp_units:
            sp = tu.source_path
            file_flags = flags_for_file(ctx, file_id_by_source.get(sp, ''))
            cpp_src = emit_translation_unit(
                tu,
                compiler=file_flags.compiler,
                int_width=file_flags.int_width,
                real_width=file_flags.real_width,
                source_map=ctx.source_map,
                session_has_program=session_has_program,
                has_native_external_modules=has_native_external_modules,
            )
            emitted[sp] = {
                "cpp": cpp_src,
                "h": emit_header(tu),
                "map": extract_line_map(cpp_src),
            }

        ctx._emitted = emitted
        return PassResult.success(input_data)
