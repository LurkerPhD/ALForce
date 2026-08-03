"""Lowering package: Fortran AST → CppIR transformation modules.

HIR-based lowering (current):
- ``expr_hir`` — HIR expression → CppExpression
- ``stmt_hir`` — HIR statement → CppStatement
- ``call_hir`` — HIR call + ABI argument wrapping
- ``io_hir``   — HIR I/O statement lowering
- ``decl_hir`` — implicit declaration generation
- ``common_hir`` — COMMON block bindings
"""
