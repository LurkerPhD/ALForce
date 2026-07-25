"""
DeepF2C compiler passes.

Each pass is a self-contained transformation in the lowering pipeline:

    Fortran AST → [HIR passes] → HIR → [Lowering passes] → CppIR → emit

Passes follow the ``Pass`` protocol defined in ``infrastructure.py``.
The canonical pipeline is defined in ``pipeline_def.py`` (single source of truth).
"""

from src.passes.infrastructure import Pass, PassContext, PassResult, PassPipeline
from src.passes.symbol_collector import SymbolCollectorPass
from src.passes.implicit_resolver import ImplicitResolverPass
from src.passes.entry_expander import EntryExpanderPass
from src.passes.lower_to_cppir import LowerToCppIRPass
from src.passes.ast_to_hir import FortranASTToHIRPass

# ── Analysis passes (each in its own file — also re-exported from analysis_passes.py) ──
from src.passes.common_layout import CommonLayoutPass
from src.passes.format_collector import FormatCollectorPass
from src.passes.cross_file_map import CrossFileMapPass
from src.passes.char_len import CharLenPass
from src.passes.call_arg_count import CallArgCountPass

from src.passes.common_lowering import CommonLoweringPass
from src.passes.body_passes import EquivAnalyzerPass, BlockDataPass, TypeDeclPass
from src.passes.cross_file import CrossFileIncludePass
from src.passes.post_passes import SaveParamPass, ParamCollectPass, BlockDataGenPass

# ── Canonical pipeline ──
from src.passes.pipeline_def import create_full_pipeline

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
    'create_full_pipeline',
]
