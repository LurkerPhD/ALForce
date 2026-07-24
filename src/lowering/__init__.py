"""Lowering package: Fortran AST → CppIR transformation modules.

Each module handles one category of Fortran constructs:
- ``context`` — LoweringContext shared state
- ``expr`` — expression lowering
- ``stmt`` — statement lowering
- ``io`` — I/O statement lowering
- ``decl`` — declaration lowering
- ``equiv`` — EQUIVALENCE code generation
"""

from src.lowering.context import LoweringContext

__all__ = ["LoweringContext"]
