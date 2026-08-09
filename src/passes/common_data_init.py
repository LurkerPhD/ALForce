"""
COMMON DATA initialization pass (CppIR post-processing).

After lowering, injects COMMON block DATA initialization into the
main() function body. Scans ctx._common_data_init (populated during
lowering by DATA statements on COMMON variables), finds the
corresponding COMMON blocks, and emits declarations + F2C_COMMON
bindings + init assignments.

All CppIR node construction lives in ``src/cpp_ir/transform.py``
(``inject_common_data_into_main``) — this pass only schedules it against
the pipeline's context (audit B2).
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.transform import inject_common_data_into_main


class CommonDataInitPass(Pass):
    """Inject COMMON DATA initialization into main().

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (ctx._cpp_units modified in-place)
    """

    name = "common-data-init"
    description = "Post-lowering COMMON DATA injection into main()"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_common_data_init", "_cpp_units", "common_blocks_ir"}
    produces: Set[str] = {"_cpp_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        common_data = ctx._common_data_init
        if not common_data:
            return PassResult.success(input_data)

        cpp_units = ctx._cpp_units or []
        if not cpp_units:
            return PassResult.success(input_data)

        common_blocks_ir = ctx.common_blocks_ir or []
        fc = ctx.fortran_compiler
        for tu in cpp_units:
            for block in tu.extern_c_blocks:
                for func in block.functions:
                    if func.is_program:
                        inject_common_data_into_main(
                            func, common_data, common_blocks_ir, fc,
                            int_width=ctx.int_width)
                        break

        return PassResult.success(input_data)
