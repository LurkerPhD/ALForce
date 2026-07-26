"""
C++ Intermediate Representation (IR) types and nodes.

This package defines the IR layer between the Fortran→C++ transformer
and the C++ emitter.  Transform produces CppIR nodes; Emitter consumes them.
"""

from src.cpp_ir.cpp_types import (
    CppType,
    CppFundamentalType,
    CppArrayType,
    CppStringType,
    CppPointerType,
    CppNamedType,
    cpp_type_to_dict,
    cpp_type_from_dict,
)

from src.cpp_ir.nodes import (
    CppTranslationUnit,
    CppExternBlock,
    CppFunction,
    CppParam,
    CppStatement,
    CppCompound,
    CppVarDecl,
    CppExprStmt,
    CppReturn,
    CppFor,
    CppIf,
    CppGoto,
    CppLabel,
    CppSwitch,
    CppCase,
    CppGlobalVar,
    CppCommonBlock,
    CppCommonMember,
    CppDataInit,
    CppLambda,
    CppStructDef,
    CppStructMember,
)

from src.cpp_ir.expressions import (
    CppExpression,
    CppLiteral,
    CppVariableRef,
    CppVoidPtrRef,
    CppPtrDeref,
    CppF2CArg,
    CppBinaryOp,
    CppUnaryOp,
    CppFunctionCall,
    CppF2CAbiCall,
    CppArrayRef,
    CppVoidPtrCast,
    CppStringLiteral,
    CppFortranArrayRef,
    CppF2CCommonBind,
    CppDeref,
    CppPtrAdd,
    CppCommaExpr,
    CppFunctionPtrCall,
    CppTemplateInstantiation,
)

from src.cpp_ir.emitter import CppEmitter
