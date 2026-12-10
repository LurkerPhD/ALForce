"""The ONE spelling of a derived-type COMPONENT access.

A deferred-length ALLOCATABLE CHARACTER component is stored by the reference
compilers as SPLIT record storage — the data pointer at the component's
declared position and the length hoisted to a hidden word at the END of the
record (gfortran) or one 48-byte rank-0 descriptor inline (ifx).  Its C++
member is therefore ``f2c::char_component_storage``, never the contiguous
``f2c::fortran_char`` a variable/dummy is, and every access must go through
the ``f2c::char_component_ref`` adapter that binds the split fields back to
the ordinary ``fortran_char`` surface (``runtime/fortran_string.h``).

This module states that wrapping ONCE, so the lowering's several
member-access producers — the expression access, the finalization walk, the
I/O item walk, the storage-designer chain — cannot spell it differently (or
forget it, which is how a finalization ``DEALLOCATE`` reached the raw
storage struct and failed to compile).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from alforce.cpp_ir.expressions import (
    CppExpression,
    CppFunctionCall,
    CppMemberAccess,
)
from alforce.type_mapping import (
    char_component_len_member_name,
    char_component_ref_type_name,
    is_char_component_storage_type,
)

if TYPE_CHECKING:
    from alforce.cpp_ir.cpp_types import CppType


def wrap_char_component_access(member_access: CppExpression,
                               member_type: Optional["CppType"],
                               target: CppExpression,
                               member_cpp_name: str,
                               via_pointer: bool,
                               ) -> CppExpression:
    """Wrap *member_access* in the ``f2c::char_component_ref`` adapter when it
    names a deferred-length ALLOCATABLE CHARACTER component.

    ``member_type`` is the component's resolved C++ type (the same one the
    struct member was declared from, via ``decl_cpp_type``); the predicate
    reads the STRUCTURED ``component_storage`` flag, never rendered text.  A
    non-CHARACTER component is returned unchanged.
    """
    if not is_char_component_storage_type(member_type):
        return member_access
    len_acc = CppMemberAccess(
        target=target,
        member=char_component_len_member_name(member_cpp_name),
        via_pointer=via_pointer,
    )
    return CppFunctionCall(
        name=char_component_ref_type_name(),
        args=[member_access, len_acc],
        is_intrinsic=True,
    )


def is_char_component_access_expr(expr: CppExpression) -> bool:
    """True when *expr* IS a wrapped component access — a call to the
    ``f2c::char_component_ref`` adapter.

    Structural predicate on the IR node's callee name (which this module
    itself spelled from the runtime-name authority), never on rendered
    output.  It lets an ``&expr`` site know the expression is a PRVALUE
    (the adapter is a function call) that must be materialized first.
    """
    return (isinstance(expr, CppFunctionCall)
            and expr.name == char_component_ref_type_name())
