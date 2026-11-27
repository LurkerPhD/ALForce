"""ALForce branch-aware compiler passes (SourceProgram -> BoundProgram -> CppIR)."""

from src.passes.infrastructure import Pass, PassContext, PassPipeline, PassResult
from src.passes.emit_pass import EmitPass
from src.passes.ast_to_hir import FortranASTToHIRPass
from src.passes.association_closure import AssociationClosurePass
from src.passes.bound_lowering import BoundLoweringPass
from src.passes.bound_validation import BoundValidationPass
from src.passes.collection_validation import CollectionValidationPass
from src.passes.declaration_collect import DeclarationCollectPass
from src.passes.implicit_entity import ImplicitEntityPass
from src.passes.name_export_plan import NameExportPlanPass
from src.passes.operation_plan import OperationPlanPass
from src.passes.pipeline_def import create_full_pipeline
from src.passes.reference_inventory import ReferenceInventoryPass
from src.passes.scope_collect import ScopeCollectPass
from src.passes.semantic_seal import SemanticSealPass
from src.passes.semantic_solve import SemanticSolvePass
from src.passes.source_validation import SourceValidationPass
from src.passes.storage_lifecycle_plan import StorageLifecyclePlanPass

__all__ = [
    "Pass",
    "PassContext",
    "PassResult",
    "PassPipeline",
    "FortranASTToHIRPass",
    "SourceValidationPass",
    "ScopeCollectPass",
    "DeclarationCollectPass",
    "AssociationClosurePass",
    "ImplicitEntityPass",
    "ReferenceInventoryPass",
    "CollectionValidationPass",
    "SemanticSolvePass",
    "OperationPlanPass",
    "StorageLifecyclePlanPass",
    "NameExportPlanPass",
    "SemanticSealPass",
    "BoundValidationPass",
    "BoundLoweringPass",
    "EmitPass",
    "create_full_pipeline",
]
