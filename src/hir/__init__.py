"""
High-level Intermediate Representation (HIR).

HIR represents Fortran program units with all semantic information
resolved — types, COMMON layouts, EQUIVALENCE aliases, ENTRY dispatch,
FORMAT strings, etc.

It is the bridge between the Fortran AST (parse output) and the
CppIR (codegen input).  Each lowering pass consumes HIR and produces
more-lowered HIR, until the final pass produces CppIR.
"""

from src.hir.nodes import (
    # Units
    HirUnit, HirUnitKind,
    # Symbols
    HirSymbol, HirParam, HirEntry, HirDim,
    # Statements
    HirStmt, HirAssignment, HirCall, HirIf, HirElseIf,
    HirArithmeticIf, HirDoLoop, HirGoto, HirReturn, HirStop,
    HirContinue, HirCycle, HirExit, HirSelectCase, HirCase,
    HirCaseSelector, HirIoStmt, HirFormat, HirDataStmt, HirDataPair,
    HirAllocate, HirAllocation, HirDeallocate, HirWhere, HirElsewhere,
    HirDeclaration,
    # Expressions
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor,
    # COMMON / EQUIVALENCE
    HirCommonBlock, HirCommonMember,
    HirEquivalenceGroup, HirEquivMember,
)
from src.hir.serialize import hir_to_dict, hir_from_dict

__all__ = [
    'HirUnit', 'HirUnitKind',
    'HirSymbol', 'HirParam', 'HirEntry', 'HirDim',
    'HirStmt', 'HirAssignment', 'HirCall', 'HirIf', 'HirElseIf',
    'HirArithmeticIf', 'HirDoLoop', 'HirGoto', 'HirReturn', 'HirStop',
    'HirContinue', 'HirCycle', 'HirExit', 'HirSelectCase', 'HirCase',
    'HirCaseSelector', 'HirIoStmt', 'HirFormat', 'HirDataStmt', 'HirDataPair',
    'HirAllocate', 'HirAllocation', 'HirDeallocate', 'HirWhere', 'HirElsewhere',
    'HirDeclaration',
    'HirExpr', 'HirLiteral', 'HirVariable', 'HirArrayRef', 'HirSubstringRef',
    'HirBinaryOp', 'HirUnaryOp', 'HirFunctionCall', 'HirMemberAccess',
    'HirImpliedDo', 'HirArrayConstructor',
    'HirCommonBlock', 'HirCommonMember',
    'HirEquivalenceGroup', 'HirEquivMember',
    'hir_to_dict', 'hir_from_dict',
]
