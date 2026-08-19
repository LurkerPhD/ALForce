"""
EmitPass — CppIR → C++ source text emission.

Runs as the final pass in the pipeline, converting ``CppTranslationUnit``
nodes into ``.cpp``/``.h`` source text stored in ``ctx._emitted``.

Previously this logic lived outside the pipeline in step6 (now step6_transpile.py).
"""

from __future__ import annotations

from typing import Set
from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.cpp_ir.emitter import emit_translation_unit, emit_header, extract_line_map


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
    requires: Set[str] = {"_cpp_units"}
    produces: Set[str] = {"_emitted"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units = ctx._cpp_units
        emitted = {}
        file_id_by_source = {
            hu.source_file: hu.file_id
            for hu in getattr(ctx, 'hir_units', [])
        }

        for tu in cpp_units:
            sp = tu.source_path
            file_flags = flags_for_file(ctx, file_id_by_source.get(sp, ''))
            cpp_src = emit_translation_unit(
                tu,
                compiler=file_flags.compiler,
                int_width=file_flags.int_width,
                real_width=file_flags.real_width,
                source_map=ctx.source_map,
            )
            emitted[sp] = {
                "cpp": cpp_src,
                "h": emit_header(tu),
                "map": extract_line_map(cpp_src),
            }

        ctx._emitted = emitted
        return PassResult.success(input_data)
