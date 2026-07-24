"""
DeepF2C compiler passes.

Each pass is a self-contained transformation in the lowering pipeline:

    Fortran AST → [HIR passes] → HIR → [Lowering passes] → CppIR → emit

Passes follow the ``Pass`` protocol defined in ``infrastructure.py``.
"""

from src.passes.infrastructure import Pass, PassContext, PassResult, PassPipeline
from src.passes.symbol_collector import SymbolCollectorPass
from src.passes.implicit_resolver import ImplicitResolverPass
from src.passes.entry_expander import EntryExpanderPass
from src.passes.lower_to_cppir import LowerToCppIRPass

__all__ = [
    'Pass', 'PassContext', 'PassResult', 'PassPipeline',
    'SymbolCollectorPass',
    'ImplicitResolverPass',
    'EntryExpanderPass',
    'LowerToCppIRPass',
]
