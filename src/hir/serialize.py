"""
HIR serialization utilities.

Converts HIR nodes to/from JSON-compatible dicts for pipeline
intermediate files (``hir.json``).
"""

from __future__ import annotations
from enum import Enum
from typing import Any, Dict, List

from src.hir.nodes import (
    HirUnit, HirUnitKind,
    HirSymbol, HirParam, HirEntry, HirDim,
    HirStmt, HirAssignment, HirCall, HirIf, HirElseIf,
    HirArithmeticIf, HirDoLoop, HirGoto, HirReturn, HirStop,
    HirContinue, HirCycle, HirExit, HirSelectCase, HirCase,
    HirCaseSelector, HirIoStmt, HirFormat, HirDataStmt, HirDataPair,
    HirAllocate, HirAllocation, HirDeallocate, HirWhere, HirElsewhere,
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor,
    HirCommonBlock, HirCommonMember,
    HirEquivalenceGroup, HirEquivMember,
)
from src.cpp_ir.cpp_types import cpp_type_to_dict, cpp_type_from_dict


# ═══════════════════════════════════════════════════════════════════
# Public API
# ═══════════════════════════════════════════════════════════════════

def hir_to_dict(node) -> dict:
    """Serialize any HIR node to a JSON-compatible dict."""
    if node is None:
        return None
    if isinstance(node, list):
        return [hir_to_dict(n) for n in node]
    if not hasattr(node, '__dataclass_fields__'):
        return node

    result: Dict[str, Any] = {}
    result['__type__'] = type(node).__name__

    for fname in node.__dataclass_fields__:
        value = getattr(node, fname)
        # Enums → name string
        if isinstance(value, Enum):
            result[fname] = value.name
        # HirExpr / HirStmt subclasses
        elif hasattr(value, '__dataclass_fields__'):
            result[fname] = hir_to_dict(value)
        # Lists
        elif isinstance(value, list):
            result[fname] = [hir_to_dict(v) for v in value]
        # Dicts
        elif isinstance(value, dict):
            result[fname] = {k: hir_to_dict(v) for k, v in value.items()}
        # CppType
        elif hasattr(value, '__dataclass_fields__') and type(value).__module__.startswith('src.cpp_ir'):
            result[fname] = cpp_type_to_dict(value)
        # SourceLocation
        elif hasattr(value, 'file') and hasattr(value, 'line'):
            result[fname] = {'file': value.file, 'line': value.line, 'col': value.col}
        else:
            result[fname] = value

    return result


def hir_from_dict(d: dict) -> Any:
    """Deserialize a dict back to HIR nodes.

    This is a partial implementation for pipeline I/O.
    Full round-trip is not the primary use case — HIR is
    primarily consumed in-memory during lowering.
    """
    if not isinstance(d, dict) or '__type__' not in d:
        return d

    # Stub: in practice, HIR is passed in-memory between passes,
    # not serialized to JSON.  This function exists for debugging.
    return d
