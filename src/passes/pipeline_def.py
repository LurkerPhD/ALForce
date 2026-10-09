"""
Canonical Pass pipeline definitions — SINGLE SOURCE OF TRUTH.

All pipeline stages import their pass sequences from this module.
Eliminates duplicate pipeline definitions.

Pipeline::

    Fortran AST (dict) → [40 passes] → C++ source text (ctx._emitted)

    Adding a new pass?  Add it ONCE here and all consumers pick it up.
"""

from __future__ import annotations

from src.passes.infrastructure import PassPipeline
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.hir_validation import HIRValidationPass
from src.passes.hir_validation import HIRPreLoweringValidationPass
from src.passes.expr_type_resolution import ExprTypeResolutionPass
from src.passes.symbol_collector import SymbolCollectorPass
from src.passes.cray_pointer_resolver import CrayPointerResolverPass
from src.passes.implicit_resolver import ImplicitResolverPass
from src.passes.stmt_func_detect import StatementFunctionPass
from src.passes.entry_expander import EntryExpanderPass

# ── Analysis passes (split into individual files) ──
from src.passes.common_layout import CommonLayoutPass
from src.passes.format_collector import FormatCollectorPass
from src.passes.namelist_resolve_pass import NamelistResolvePass
from src.passes.cross_file_map import CrossFileMapPass
from src.passes.char_len import CharLenPass
from src.passes.array_result_pass import ArrayResultPass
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
from src.passes.kind_resolution import KindResolutionPass
from src.passes.char_len_resolution import CharLenResolutionPass
from src.passes.lower_to_cppir import LowerToCppIRPass
from src.passes.char_to_hollerith import CharToHollerithPass
from src.passes.hollerith_resolve_pass import HollerithResolvePass
from src.passes.cray_fixup import CrayPointerFixupPass
from src.passes.common_data_init import CommonDataInitPass
from src.passes.write_hoist import WriteFuncHoistPass
from src.passes.emit_pass import EmitPass


def create_full_pipeline() -> PassPipeline:
    """Return the canonical 42-pass pipeline: Fortran AST → C++ source text.

    Phase layout:
      1: passes 0-7   = AST→HIR  (8 analysis passes)
      2: passes 8-23  = cross-unit analysis (16 passes)
      3: passes 24-31 = flow & ABI + pre-lowering HIR gate (8 passes)
      4: passes 32-37 = storage & lowering (6 passes)
      5: passes 38-40 = post-lowering fixups (3 passes)
      6: pass  41     = emission (1 pass)

    After all Phase 2+ passes are migrated from raw AST to HIR,
    the AST is automatically purged after Phase 1 (pass index 7)
    via purge_ast_after_n_passes=8.  Any attempt by a Phase 2+ pass
    to read ``input_data`` will crash with ``NoneType`` error,
    enforcing the architectural invariant.

    The pipeline converts ``parse.json`` dicts into C++ ``.cpp``/``.h``
    source text stored on ``ctx._emitted``.

    Used by step6 (transpile) and tests.
    """
    pipeline = PassPipeline(list(_PIPELINE_PASSES))
    # ── AST purge: after Phase 1 completes, raw dict AST is discarded ──
    pipeline.purge_ast_after_n_passes = 8
    return pipeline


# ── Phase 1: AST → HIR (8 passes) ──
_PHASE1_PASSES = [
    FortranASTToHIRPass(),         # 0  dict AST → typed HIR nodes
    HIRValidationPass(),           # 1  HIR structural validation
    SymbolCollectorPass(),         # 2  global symbols, COMMON blocks
    ModuleUsePass(),               # 3  module variables + USE import mapping
    CrayPointerResolverPass(),     # 4  Cray pointee → HirSymbol fields
    # 5  detect stmt funcs BEFORE implicit typing — ImplicitResolverPass
    #    asks whether a name is a procedure this unit defines, and the answer
    #    lives on `HirAssignment.is_stmt_func`, which THIS pass sets.  It only
    #    needs `hir_units` + `global_symbols` (SymbolCollector, pass 2), and
    #    its array-ness test reads `is_array`, set by ast_to_hir (pass 0) and
    #    SymbolCollector.  Running it after ImplicitResolverPass made that
    #    question unanswerable, so a statement function the unit defines and
    #    never CALLS got `f2c_i4 and_ = {0};` minted beside the emitter's
    #    `auto and_ = [&](...)` lambda ('redefinition of and_').
    StatementFunctionPass(),       # 5  detect stmt funcs BEFORE typing
    ImplicitResolverPass(),        # 6  implicit type resolution
    EntryExpanderPass(),           # 7  ENTRY point detection
]

# ── Phase 2: Cross-unit analysis (16 passes) ──
_PHASE2_PASSES = [
    KindResolutionPass(),          # 8  resolve USE-imported kind-selector names
    CharLenResolutionPass(),       # 9  resolve USE-imported CHARACTER length specs
    CommonLayoutPass(),            # 10 COMMON byte offsets and member types
    EquivAnalyzerPass(),           # 11 EQUIVALENCE group collection
    CommonLoweringPass(),          # 12 COMMON → CppIR nodes (after equiv)
    BlockDataPass(),               # 13 BlockData DATA init
    TypeDeclPass(),                # 14 type declaration collection
    DeclResolutionPass(),          # 15 resolve all decls → HirSymbol.cpp_type
    ParamTypeResolutionPass(),     # 16 resolve param types (void* deref)
    FormatCollectorPass(),         # 17 FORMAT label → format string mapping
    NamelistResolvePass(),         # 18 NAMELIST group → variable list resolution
    CrossFileMapPass(),            # 19 function → defining file mapping
    CharLenPass(),                 # 20 CHARACTER*(*) detection + HirSymbol
    ArrayResultPass(),             # 21 array-valued function result detection
    CalleeSignaturePass(),         # 22 pre-compute callee parameter types
]

# ── Phase 3: Flow & ABI analysis (9 passes) ──
_PHASE3_PASSES = [
    # GenericInterfaceResolvePass must run BEFORE OperatorOverloadResolvePass.
    # A generic interface NAME has no callee signature of its own, so the type
    # authority (ExprTypeResolutionPass -> _call_type) deliberately refuses to
    # answer a type for a reference still spelled as the generic — its answer
    # is the specific this pass rewrites the reference to.  OperatorOverload
    # picks the specific of a defined operator from its OPERANDS' types
    # (F2018 15.5.2.4), asked of that same authority, so a generic-call operand
    # must already be rewritten: otherwise the operand is untyped, no specific
    # is selected, and the defined operator stays a HirBinaryOp, which the
    # H008 gate then rejects (no intrinsic meaning to fall back on).  Measured:
    # ``conv(3) .myop. 4`` (module-level operator) and
    # ``to_uni('abc') .hastag. x`` (type-bound).
    GenericInterfaceResolvePass(), # 24 resolve generic interface calls
    OperatorOverloadResolvePass(), # 25 resolve operator/assignment overloads
    FlowAnalysisPass(),            # 26 DO loop flow analysis
    CrossFileIncludePass(),        # 27 cross-file #include directives
    ExprTypeResolutionPass(),      # 28 resolve semantic type of every HIR expr
    # CallABIClassifierPass must run AFTER ExprTypeResolutionPass: the
    # hidden CHARACTER length of an actual argument is taken from the
    # argument's semantic type (HirExpr.cpp_type — e.g. a derived-type
    # member or array element), which only exists once the type pass ran.
    CallABIClassifierPass(),       # 29 classify call arg ABI → HirCallArg
    # CallArgCountPass must run AFTER CallABIClassifierPass: its count of
    # ABI arg slots per callee includes the hidden CHARACTER length slots
    # that the classifier wrote onto HirCallArg (char_star / char_star_null
    # / array+char_len) — the single authority for how many slots a call
    # site carries.  Running earlier counted only visible actuals, so a
    # callee with a surplus CHARACTER actual was padded one slot short and
    # the C++ build failed against the call site ('too many arguments').
    CallArgCountPass(),            # 30 max ABI arg slots per callee
    # ForwardDeclPass must run AFTER CallABIClassifierPass: its
    # _count_call_args → max_call_arg_counts reads the arg_abi / char_len classification
    # (char_star / char_star_null / array+char_len) that the classifier
    # wrote onto HirCallArg — the single authority for how many hidden
    # CHARACTER length slots a call site carries.  Running earlier made
    # the fallback extern reserve too few void* slots and the C++ build
    # failed against the call sites ('too many arguments').
    ForwardDeclPass(),             # 31 cross-file forward declarations
    HIRPreLoweringValidationPass(),  # 32 pre-lowering HIR gate (C4 + H007 + H008)
]

# ── Phase 4: Storage & lowering (6 passes) ──
_PHASE4_PASSES = [
    SaveParamPass(),               # 33 SAVE/PARAMETER symtab registration
    ParamCollectPass(),            # 34 PARAMETER constant collection
    BlockDataGenPass(),            # 35 BlockData constructor generation
    CharToHollerithPass(),         # 36 CHARACTER→INTEGER → Hollerith
    HollerithResolvePass(),        # 37 HOLLERITH→CHARACTER for CHARACTER targets
    LowerToCppIRPass(),            # 38 Fortran → CppIR lowering
]

# ── Phase 5: Post-lowering fixups (3 passes) ──
_PHASE5_PASSES = [
    CrayPointerFixupPass(),        # 39 Cray pointer fixup (post-lowering)
    CommonDataInitPass(),          # 40 COMMON data initialization
    WriteFuncHoistPass(),          # 41 hoist func calls from single-item WRITE
]

# ── Phase 6: Emission (1 pass) ──
_PHASE6_PASSES = [
    EmitPass(),                    # 42 CppIR → .cpp/.h source text
]

_PIPELINE_PASSES = (_PHASE1_PASSES + _PHASE2_PASSES + _PHASE3_PASSES
                    + _PHASE4_PASSES + _PHASE5_PASSES + _PHASE6_PASSES)
