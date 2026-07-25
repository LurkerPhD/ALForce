"""
CppIR-level analysis utilities — pure functions operating on CppIR trees.

These are NOT passes — they are general-purpose helper functions
for traversing and analyzing CppIR node structures.  Placed here
rather than in lowering/ or passes/ to avoid circular dependencies
and maintain clear layer separation.
"""

from __future__ import annotations
from typing import List

from src.cpp_ir.nodes import (
    CppStatement, CppCompound, CppFor, CppWhile, CppIf,
    CppGoto, CppLabel, CppSwitch,
)


def body_has_goto_to(stmts: List[CppStatement], target_label: int) -> bool:
    """Check if any CppGoto (recursive) targets the given label.

    Traverses CppCompound, CppFor, CppWhile, CppIf, and CppSwitch bodies.
    """
    for s in stmts:
        if isinstance(s, CppGoto) and s.label == target_label:
            return True
        if isinstance(s, CppCompound) and body_has_goto_to(s.stmts, target_label):
            return True
        if isinstance(s, CppFor) and body_has_goto_to(s.body, target_label):
            return True
        if isinstance(s, CppWhile) and body_has_goto_to(s.body, target_label):
            return True
        if isinstance(s, CppIf):
            if body_has_goto_to(s.then_body, target_label):
                return True
            if body_has_goto_to(s.else_body, target_label):
                return True
        if isinstance(s, CppSwitch):
            for c in s.cases:
                if body_has_goto_to(c.body, target_label):
                    return True
    return False
