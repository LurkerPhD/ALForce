"""
Canonical Pass pipeline definitions — SINGLE SOURCE OF TRUTH.

All pipeline stages import their pass sequences from this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.association_closure import AssociationClosurePass
from src.passes.bound_lowering import BoundLoweringPass
from src.passes.bound_validation import BoundValidationPass
from src.passes.collection_validation import CollectionValidationPass
from src.passes.declaration_collect import DeclarationCollectPass
from src.passes.emit_pass import EmitPass
from src.passes.implicit_entity import ImplicitEntityPass
from src.passes.infrastructure import PassPipeline
from src.passes.name_export_plan import NameExportPlanPass
from src.passes.operation_plan import OperationPlanPass
from src.passes.reference_inventory import ReferenceInventoryPass
from src.passes.scope_collect import ScopeCollectPass
from src.passes.semantic_seal import SemanticSealPass
from src.passes.semantic_solve import SemanticSolvePass
from src.passes.source_validation import SourceValidationPass
from src.passes.storage_lifecycle_plan import StorageLifecyclePlanPass


def create_full_pipeline(
    *, output_dirs: Mapping[Path, str] | None = None
) -> PassPipeline:
    """Return the canonical M2 bound pipeline: SourceProgram -> BoundProgram -> CppIR -> C++."""
    pipeline = PassPipeline([
        BoundLoweringPass(output_dirs=output_dirs) if cls is BoundLoweringPass else cls()
        for cls in (*_PHASE1_PASS_CLASSES, *_PHASE2_PASS_CLASSES)
    ])
    pipeline.purge_ast_after_n_passes = 8
    return pipeline


# ── Phase 1: Source decoding & semantic collection (8 passes, purged at 8) ──
_PHASE1_PASS_CLASSES = (
    FortranASTToHIRPass,         # 0  decode SourceProgram payload
    SourceValidationPass,        # 1  validate decoded SourceProgram schemas
    ScopeCollectPass,            # 2  merge guard domain & collect PROGRAM scopes
    DeclarationCollectPass,      # 3  collect explicit declarations & attributes
    AssociationClosurePass,      # 4  close host/USE/COMMON associations
    ImplicitEntityPass,          # 5  synthesize implicit scalars outside IMPLICIT NONE
    ReferenceInventoryPass,      # 6  inventory all identifier references
    CollectionValidationPass,    # 7  gate Phase 1 completeness before AST purge
)

# ── Phase 2: Semantic solve, planning, sealing & post-seal lowering (8 passes) ──
_PHASE2_PASS_CLASSES = (
    SemanticSolvePass,           # 8  solve PARAMETER SCCs, guarded types, references
    OperationPlanPass,           # 9  construct AccessPlan and IOPlan records
    StorageLifecyclePlanPass,    # 10 compute scalar TypeLayout and StoragePlan records
    NameExportPlanPass,          # 11 allocate ABI names, ExportPlans, BoundNodes
    SemanticSealPass,            # 12 seal SemanticBuilder into BoundProgram
    BoundValidationPass,         # 13 validate sealed BoundProgram & legacy isolation
    BoundLoweringPass,           # 14 lower BoundProgram to CppTranslationUnit
    EmitPass,                    # 15 emit CppIR -> .cpp/.h source text
)
