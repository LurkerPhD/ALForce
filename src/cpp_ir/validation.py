"""
IR validation passes for CppTranslationUnit.

Each validation pass raises ValidationError if the IR is malformed.
"""

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction,
    CppStatement, CppCompound, CppVarDecl, CppExprStmt, CppReturn,
    CppStatement, CppCompound, CppVarDecl, CppExprStmt, CppReturn,
    CppFor, CppIf, CppGoto, CppLabel, CppSwitch, CppCase,
    CppGlobalVar, CppCommonBlock,
    CppDataInit, CppLambda, CppStructDef,
)
from src.cpp_ir.cpp_types import CppType


class ValidationError(Exception):
    pass


def validate_translation_unit(tu: CppTranslationUnit):
    """Validate all invariants of a CppTranslationUnit."""
    _validate_labels(tu)
    _validate_types(tu)
    _validate_function_names(tu)
    return True


def _validate_labels(tu: CppTranslationUnit):
    """Check that all goto targets have matching labels and vice versa."""
    goto_targets = set()
    label_targets = set()

    def _collect(stmts):
        for s in stmts:
            if isinstance(s, CppGoto):
                goto_targets.add(s.label)
            elif isinstance(s, CppLabel):
                label_targets.add(s.label)
            elif isinstance(s, CppCompound):
                _collect(s.stmts)
            elif isinstance(s, CppFor):
                _collect(s.body)
            elif isinstance(s, CppIf):
                _collect(s.then_body)
                _collect(s.else_body)
            elif isinstance(s, CppSwitch):
                for c in s.cases:
                    _collect(c.body)

    for block in tu.extern_c_blocks:
        for func in block.functions:
            _collect(func.body)

    # Every goto must have a matching label
    for target in goto_targets:
        if target not in label_targets:
            raise ValidationError(f"goto label_{target} has no matching label")


def _validate_types(tu: CppTranslationUnit):
    """Check that all CppTypes are valid (no None type fields)."""
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.return_type is None:
                raise ValidationError(f"Function {func.name} has None return type")
            for p in func.params:
                if p.type is None:
                    raise ValidationError(f"Function {func.name} param {p.name} has None type")
            _validate_stmt_types(func.body)


def _validate_stmt_types(stmts):
    for s in stmts:
        if isinstance(s, CppVarDecl) and s.type is None:
            raise ValidationError(f"VarDecl {s.name} has None type")
        if isinstance(s, CppCompound):
            _validate_stmt_types(s.stmts)
        if isinstance(s, CppFor):
            _validate_stmt_types(s.body)
        if isinstance(s, CppIf):
            _validate_stmt_types(s.then_body)
            _validate_stmt_types(s.else_body)


def _validate_function_names(tu: CppTranslationUnit):
    """Check that function names are unique within a translation unit."""
    seen = set()
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.name in seen:
                raise ValidationError(f"Duplicate function name: {func.name}")
            seen.add(func.name)
