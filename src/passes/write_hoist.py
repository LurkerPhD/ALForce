"""
WRITE statement function-call hoisting pass (CppIR post-processing).

After lowering, scans CppIR for WRITE statements where a single item is a
non-intrinsic user function call.  Hoists the call into a temporary variable
before the WRITE to prevent the runtime's nested-I/O depth counter from
suppressing the function's internal I/O.

All CppIR body transformation lives in ``src/cpp_ir/transform.py``
``hoist_write_func_calls`` — this pass only schedules it (audit B2).
"""

from __future__ import annotations
from typing import Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.transform import hoist_write_func_calls


class WriteFuncHoistPass(Pass):
    """Hoist function calls from single-item WRITE I/O lists.

    When a WRITE statement has exactly one item that is a non-intrinsic
    function call, hoist the call into a temporary variable before the
    write.  The write then references the temporary instead.
    """

    name = "write-func-hoist"
    description = "Hoist function calls from single-item WRITE I/O lists"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_cpp_units"}
    produces: Set[str] = {"_cpp_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units = ctx._cpp_units or []
        if not cpp_units:
            return PassResult.success(input_data)

        hoist_write_func_calls(cpp_units)
        return PassResult.success(input_data)
