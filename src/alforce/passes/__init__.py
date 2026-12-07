"""ALForce branch-aware compiler passes (SourceProgram -> BoundProgram -> CppIR)."""

from alforce.passes.infrastructure import Pass, PassContext, PassPipeline, PassResult
from alforce.passes.emit_pass import EmitPass
from alforce.passes.ast_to_hir import FortranASTToHIRPass
from alforce.passes.association_closure import AssociationClosurePass
from alforce.passes.bound_lowering import BoundLoweringPass
from alforce.passes.bound_validation import BoundValidationPass
from alforce.passes.collection_validation import CollectionValidationPass
from alforce.passes.declaration_collect import DeclarationCollectPass
from alforce.passes.implicit_entity import ImplicitEntityPass
from alforce.passes.name_export_plan import NameExportPlanPass
from alforce.passes.operation_plan import OperationPlanPass
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.passes.reference_inventory import ReferenceInventoryPass
from alforce.passes.scope_collect import ScopeCollectPass
from alforce.passes.semantic_seal import SemanticSealPass
from alforce.passes.semantic_solve import SemanticSolvePass
from alforce.passes.source_validation import SourceValidationPass
from alforce.passes.storage_lifecycle_plan import StorageLifecyclePlanPass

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
