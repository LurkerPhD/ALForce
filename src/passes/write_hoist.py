"""
WRITE statement function-call hoisting pass (CppIR post-processing).

After lowering, scans CppIR for WRITE statements where a single item is a
non-intrinsic user function call.  Hoists the call into a temporary variable
before the WRITE to prevent the runtime's nested-I/O depth counter from
suppressing the function's internal I/O.

This matches ifort behavior where a function called as the sole item in a
WRITE statement executes its internal WRITE as an independent I/O statement
(not suppressed).  Adapted from the reference generator.py hoisting logic.
"""

from __future__ import annotations
from typing import List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import (
    CppTranslationUnit, CppFunction, CppVarDecl, CppWriteStmt,
    CppStatement, CppCompound, CppWhile, CppFor, CppIf,
    CppSwitch, CppForallStmt, CppGoto, CppLabel)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.expressions import (
    CppF2CAbiCall, CppFunctionCall, CppVariableRef, CppExpression)


class WriteFuncHoistPass(Pass):
    """Hoist function calls from single-item WRITE I/O lists.

    When a WRITE statement has exactly one item that is a non-intrinsic
    function call, hoist the call into a temporary variable before the
    write.  The write then references the temporary instead.
    """

    name = "write-func-hoist"
    description = "Hoist function calls from single-item WRITE I/O lists"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_cpp_units"}
    produces: Set[str] = {"_cpp_units"}

    def __init__(self) -> None:
        super().__init__()
        self._tmp_counter = 0

    def _is_user_func_call(self, expr: CppExpression) -> bool:
        """True if expr is a non-intrinsic user function call."""
        if isinstance(expr, CppF2CAbiCall):
            return True
        if isinstance(expr, CppFunctionCall) and not expr.is_intrinsic:
            return True
        return False

    def _should_hoist(self, stmt: CppWriteStmt) -> bool:
        """True if this write should be hoisted: single item, user func call.

        Skips internal writes (sprintf, i.e. WRITE to CHARACTER variable)
        because:
        1. The nested-I/O depth concern only applies to external WRITE
        2. Hoisting into temp variables can cause C++ 'crosses initialization'
           errors when GOTO jumps cross the temp declarations.
        """
        if stmt.internal_file:
            return False
        if len(stmt.items) != 1:
            return False
        item = stmt.items[0]
        return self._is_user_func_call(item)

    def _hoist_write(self, stmt: CppWriteStmt) -> List[CppStatement]:
        """Replace write with temp var decl + write using temp var."""
        tmp_name = f"_f2c_wtmp_{self._tmp_counter}"
        self._tmp_counter += 1

        temp_decl = CppVarDecl(
            name=tmp_name,
            type=CppFundamentalType("auto", 0),
            init_expr=stmt.items[0],
        )
        stmt.items[0] = CppVariableRef(name=tmp_name)
        return [temp_decl, stmt]

    def _has_goto_or_label(self, stmts: List[CppStatement]) -> bool:
        """True if the statement list (recursively) contains any goto/label.

        A hoisted temp declaration inserted into a body containing GOTO/LABEL
        structures could be crossed by a jump (e.g. ``IF (...) GO TO <label>``
        whose target lies after the declaration), which g++ rejects with
        'jump crosses initialization'.  Wrapping the hoisted declaration +
        write in a compound block keeps the temporary's scope local so any
        GOTO can jump across it legally, without changing execution order.
        """
        for s in stmts:
            if isinstance(s, (CppGoto, CppLabel)):
                return True
            if isinstance(s, CppCompound):
                if self._has_goto_or_label(s.stmts):
                    return True
            elif isinstance(s, CppWhile):
                if s.body and self._has_goto_or_label(s.body):
                    return True
            elif isinstance(s, CppFor):
                if s.body and self._has_goto_or_label(s.body):
                    return True
            elif isinstance(s, CppIf):
                if s.then_body and self._has_goto_or_label(s.then_body):
                    return True
                if s.else_body and self._has_goto_or_label(s.else_body):
                    return True
            elif isinstance(s, CppSwitch):
                for case in s.cases:
                    if self._has_goto_or_label(case.body):
                        return True
            elif isinstance(s, CppForallStmt):
                if s.body and self._has_goto_or_label(s.body):
                    return True
        return False

    def _process_body(self, body: List[CppStatement]) -> List[CppStatement]:
        """Recursively process statements, hoisting as needed."""
        # When this body contains GOTO/LABEL structures, a hoisted declaration
        # could be crossed by a jump targeting a later label (g++: 'jump
        # crosses initialization').  Guard the hoisted decl + write with a
        # compound block so the temporary's scope stays local and any GOTO can
        # legally jump across it without changing semantics.
        guard_hoists = self._has_goto_or_label(body)
        result: List[CppStatement] = []
        for s in body:
            self._walk_children(s)
            if isinstance(s, CppWriteStmt) and self._should_hoist(s):
                hoisted = self._hoist_write(s)
                if guard_hoists:
                    result.append(CppCompound(stmts=hoisted))
                else:
                    result.extend(hoisted)
            else:
                result.append(s)
        return result

    def _walk_children(self, stmt: CppStatement) -> None:
        """Recurse into compound statements and process their bodies."""
        if isinstance(stmt, CppCompound):
            stmt.stmts = self._process_body(stmt.stmts)
        elif isinstance(stmt, CppWhile):
            if stmt.body:
                stmt.body = self._process_body(stmt.body)
        elif isinstance(stmt, CppFor):
            if stmt.body:
                stmt.body = self._process_body(stmt.body)
        elif isinstance(stmt, CppIf):
            if stmt.then_body:
                stmt.then_body = self._process_body(stmt.then_body)
            if stmt.else_body:
                stmt.else_body = self._process_body(stmt.else_body)
        elif isinstance(stmt, CppSwitch):
            for case in stmt.cases:
                case.body = self._process_body(case.body)
        elif isinstance(stmt, CppForallStmt):
            if stmt.body:
                stmt.body = self._process_body(stmt.body)

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units: List[CppTranslationUnit] = ctx._cpp_units or []
        if not cpp_units:
            return PassResult.success(input_data)

        for tu in cpp_units:
            for block in tu.extern_c_blocks:
                for func in block.functions:
                    func.body = self._process_body(func.body)

        return PassResult.success(input_data)
