"""
Fortran AST → C++ IR transform.

The transformer converts the Fortran-side AST (read from ``parse.json``)
into CppIR nodes (``src/cpp_ir/nodes.py``).  It is the bridge between
the frontend (parser + semantic analysis) and the backend (C++ emitter).
"""

from src.transformer.transformer import FortranToCppTransformer
