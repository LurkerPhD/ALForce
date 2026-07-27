"""
Canonical Pass pipeline definitions — SINGLE SOURCE OF TRUTH.

All pipeline stages import their pass sequences from this module.
Eliminates duplicate pipeline definitions.

Pipeline::

    Fortran AST (dict) → [33 passes] → C++ source text (ctx._emitted)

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
from src.passes.callee_signature_pass import CalleeSignaturePass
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
    """Return the canonical 34-pass pipeline: Fortran AST → C++ source text.

    Phase layout:
      1: passes 0-6   = AST→HIR  (7 analysis passes)
      2: passes 7-17  = cross-unit analysis (11 passes)
      3: passes 18-23 = flow & ABI (6 passes)
      4: passes 24-29 = storage & lowering (6 passes)
      5: passes 30-31 = post-lowering fixups (2 passes)
      6: pass  32     = emission (1 pass)

    After all Phase 2+ passes are migrated from raw AST to HIR,
    the AST is automatically purged after Phase 1 (pass index 6)
    via purge_ast_after_n_passes=7.  Any attempt by a Phase 2+ pass
    to read ``input_data`` will crash with ``NoneType`` error,
    enforcing the architectural invariant.

    The pipeline converts ``parse.json`` dicts into C++ ``.cpp``/``.h``
    source text stored on ``ctx._emitted``.

    Used by step6 (transpile) and tests.
    """
    pipeline = PassPipeline(
        [
            # ── Phase 1: AST → HIR (7 passes) ──
            FortranASTToHIRPass(),         # 0  dict AST → typed HIR nodes
            SymbolCollectorPass(),         # 1  global symbols, COMMON blocks
            ModuleUsePass(),               # 2  module variables + USE import mapping
            CrayPointerResolverPass(),     # 3  Cray pointee → HirSymbol fields
            ImplicitResolverPass(),        # 4  implicit type resolution
            StatementFunctionPass(),       # 5  detect stmt funcs BEFORE lowering
            EntryExpanderPass(),           # 6  ENTRY point detection

            # ── Phase 2: Cross-unit analysis (11 passes) ──
            CommonLayoutPass(),            # 7  COMMON byte offsets and member types
            EquivAnalyzerPass(),           # 8  EQUIVALENCE group collection
            CommonLoweringPass(),          # 9  COMMON → CppIR nodes (after equiv)
            BlockDataPass(),               # 10 BlockData DATA init
            TypeDeclPass(),                # 11 type declaration collection
            DeclResolutionPass(),          # 12 resolve all decls → HirSymbol.cpp_type
            ParamTypeResolutionPass(),     # 13 resolve param types (needed for void* deref)
            FormatCollectorPass(),         # 14 FORMAT label → format string mapping
            CrossFileMapPass(),            # 15 function → defining file mapping
            CharLenPass(),                 # 16 CHARACTER*(*) detection + HirSymbol
            CallArgCountPass(),            # 17 max args per callee
            CalleeSignaturePass(),         # 18 pre-compute callee parameter types

            # ── Phase 3: Flow & ABI analysis (6 passes) ──
            OperatorOverloadResolvePass(), # 19 resolve operator/assignment overloads
            FlowAnalysisPass(),            # 19 DO loop flow analysis
            CallABIClassifierPass(),       # 20 classify call arg ABI → HirCallArg
            GenericInterfaceResolvePass(), # 21 resolve generic interface calls
            ForwardDeclPass(),             # 22 cross-file forward declarations
            CrossFileIncludePass(),        # 23 cross-file #include directives

            # ── Phase 4: Storage & lowering (6 passes) ──
            SaveParamPass(),               # 24 SAVE/PARAMETER symtab registration
            ParamCollectPass(),            # 25 PARAMETER constant collection
            BlockDataGenPass(),            # 26 BlockData constructor generation
            CharToHollerithPass(),         # 27 CHARACTER→INTEGER → Hollerith
            HollerithResolvePass(),        # 28 HOLLERITH→CHARACTER for CHARACTER targets
            LowerToCppIRPass(),            # 29 Fortran → CppIR lowering

            # ── Phase 5: Post-lowering fixups (2 passes) ──
            CrayPointerFixupPass(),        # 30 Cray pointer fixup (post-lowering)
            CommonDataInitPass(),          # 31 COMMON data initialization

            # ── Phase 6: Emission (1 pass) ──
            EmitPass(),                    # 32 CppIR → .cpp/.h source text
        ]
    )
    # ── AST purge: after Phase 1 completes, raw dict AST is discarded ──
    pipeline.purge_ast_after_n_passes = 7
    return pipeline
