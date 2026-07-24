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
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.analysis_passes import (
    CommonLayoutPass, FormatCollectorPass, CrossFileMapPass,
    CharLenPass, CallArgCountPass,
)
from src.passes.common_lowering import CommonLoweringPass
from src.passes.body_passes import EquivAnalyzerPass, BlockDataPass, TypeDeclPass
from src.passes.cross_file import CrossFileIncludePass
from src.passes.post_passes import SaveParamPass, ParamCollectPass, BlockDataGenPass

__all__ = [
    'Pass', 'PassContext', 'PassResult', 'PassPipeline',
    'SymbolCollectorPass',
    'ImplicitResolverPass',
    'EntryExpanderPass',
    'LowerToCppIRPass',
    'FortranASTToHIRPass',
    'CommonLayoutPass', 'FormatCollectorPass', 'CrossFileMapPass',
    'CharLenPass', 'CallArgCountPass',
    'CommonLoweringPass',
    'EquivAnalyzerPass', 'BlockDataPass', 'TypeDeclPass',
    'CrossFileIncludePass',
    'SaveParamPass', 'ParamCollectPass', 'BlockDataGenPass',
]
