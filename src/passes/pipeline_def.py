"""
Canonical Pass pipeline definitions — SINGLE SOURCE OF TRUTH.

All pipeline stages import their pass sequences from this module.
Eliminates duplicate pipeline definitions.

Pipeline::

    Fortran AST (dict) → [28 passes] → C++ source text (ctx._emitted)

Adding a new pass?  Add it ONCE here and all consumers pick it up.
"""

from __future__ import annotations

from src.passes.infrastructure import PassPipeline
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.symbol_collector import SymbolCollectorPass
from src.passes.cray_pointer_resolver import CrayPointerResolverPass
from src.passes.implicit_resolver import ImplicitResolverPass
from src.passes.stmt_func_detect import StatementFunctionPass
from src.passes.entry_expander import EntryExpanderPass

# ── Analysis passes (split into individual files) ──
from src.passes.common_layout import CommonLayoutPass
from src.passes.format_collector import FormatCollectorPass
from src.passes.cross_file_map import CrossFileMapPass
from src.passes.char_len import CharLenPass
from src.passes.call_arg_count import CallArgCountPass

from src.passes.common_lowering import CommonLoweringPass
from src.passes.equiv_analyzer import EquivAnalyzerPass
from src.passes.blockdata_pass import BlockDataPass
from src.passes.type_decl_pass import TypeDeclPass
from src.passes.decl_resolution import DeclResolutionPass
from src.passes.param_resolution import ParamTypeResolutionPass
from src.passes.flow_analysis import FlowAnalysisPass
from src.passes.call_abi_classifier import CallABIClassifierPass
from src.passes.forward_decls import ForwardDeclPass
from src.passes.cross_file import CrossFileIncludePass
from src.passes.operator_overload_resolve import OperatorOverloadResolvePass
from src.passes.generic_interface_resolve import GenericInterfaceResolvePass
from src.passes.save_param_pass import SaveParamPass
from src.passes.param_collect_pass import ParamCollectPass
from src.passes.blockdata_gen_pass import BlockDataGenPass
from src.passes.module_use_pass import ModuleUsePass
from src.passes.lower_to_cppir import LowerToCppIRPass
from src.passes.char_to_hollerith import CharToHollerithPass
from src.passes.hollerith_resolve_pass import HollerithResolvePass
from src.passes.cray_fixup import CrayPointerFixupPass
from src.passes.common_data_init import CommonDataInitPass
from src.passes.emit_pass import EmitPass


def create_full_pipeline() -> PassPipeline:
    """Return the canonical 28-pass pipeline: Fortran AST → C++ source text.

    The pipeline converts ``parse.json`` dicts into C++ ``.cpp``/``.h``
    source text stored on ``ctx._emitted``.

    Used by step6 (transpile) and tests.
    """
    return PassPipeline([
        # ── Phase 1: AST → HIR ──
        FortranASTToHIRPass(),         # dict AST → typed HIR nodes
        SymbolCollectorPass(),         # global symbols, COMMON blocks
        ModuleUsePass(),               # module variables + USE import mapping
        CrayPointerResolverPass(),     # Cray pointee → HirSymbol fields
        ImplicitResolverPass(),        # implicit type resolution
        StatementFunctionPass(),       # detect stmt funcs BEFORE lowering
        EntryExpanderPass(),           # ENTRY point detection

        # ── Phase 2: Cross-unit analysis ──
        CommonLayoutPass(),            # COMMON byte offsets and member types
        CommonLoweringPass(),          # COMMON → CppIR nodes
        EquivAnalyzerPass(),           # EQUIVALENCE group collection
        BlockDataPass(),               # BlockData DATA init
        TypeDeclPass(),                # type declaration collection
        DeclResolutionPass(),          # resolve all decls → HirSymbol.cpp_type
        ParamTypeResolutionPass(),     # resolve param types (needed for void* deref)
        FormatCollectorPass(),         # FORMAT label → format string mapping
        CrossFileMapPass(),            # function → defining file mapping
        CharLenPass(),                 # CHARACTER*(*) detection + HirSymbol
        CallArgCountPass(),            # max args per callee

        # ── Phase 3: Flow & ABI analysis ──
        OperatorOverloadResolvePass(), # resolve operator/assignment overloads → specific procs
        FlowAnalysisPass(),            # DO loop flow analysis
        CallABIClassifierPass(),       # classify call arg ABI → HirCallArg
        GenericInterfaceResolvePass(), # resolve generic interface calls → specific procs
        ForwardDeclPass(),             # cross-file forward declarations
        CrossFileIncludePass(),        # cross-file #include directives

        # ── Phase 4: Storage & lowering ──
        SaveParamPass(),               # SAVE/PARAMETER symtab registration
        ParamCollectPass(),            # PARAMETER constant collection
        BlockDataGenPass(),            # BlockData constructor generation
        CharToHollerithPass(),         # CHARACTER→INTEGER → Hollerith (before lowering)
        HollerithResolvePass(),        # HOLLERITH→CHARACTER for CHARACTER targets
        LowerToCppIRPass(),            # Fortran → CppIR lowering

        # ── Phase 5: Post-lowering fixups ──
        CrayPointerFixupPass(),        # Cray pointer fixup (post-lowering)
        CommonDataInitPass(),          # COMMON data initialization

        # ── Phase 6: Emission ──
        EmitPass(),                    # CppIR → .cpp/.h source text
    ])
