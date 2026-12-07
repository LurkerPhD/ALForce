"""Lowering package: post-seal BoundProgram -> CppIR transformation modules.

- ``bound_array``   — shape/descriptor/intrinsic array lowering
- ``bound_call``    — call and ABI argument lowering from sealed CallPlans
- ``bound_context`` — immutable emission context container
- ``bound_expr``    — expression lowering from sealed BoundProgram facts
- ``bound_final``   — finalization and allocation lifecycle lowering
- ``bound_guards``  — guarded-value case projection and branching helpers
- ``bound_proc``    — procedure signature and dummy parameter lowering
- ``bound_stmt``    — statement, construct, and I/O lowering
- ``bound_unit``    — translation-unit header/module/subprogram lowering
"""
