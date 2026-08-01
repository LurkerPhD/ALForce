"""
AST traversal utilities for parse_result (dict-based Fortran AST).

Provides a generic walker to eliminate the repeated
``for finfo in files → for unit in units → for child in contains``
pattern duplicated across analysis passes.
"""

from __future__ import annotations
from typing import Callable, Dict, List, Any


def walk_units(parse_result: dict,
               visitor: Callable[[dict, str], None]):
    """Walk all program units in a parse_result dict.

    Calls ``visitor(unit_dict, file_id)`` for every unit
    (including units nested via ``contains``) in every file.

    Args:
        parse_result: The top-level parse.json structure.
        visitor: Called once per unit with (unit_dict, file_id).
    """
    files = parse_result.get("files", [])
    for finfo in files:
        if finfo.get("status") != "ok":
            continue
        file_id = finfo.get("id", "")
        for unit in finfo.get("units", []):
            _walk_unit(unit, file_id, visitor)


def _walk_unit(unit: dict, file_id: str,
               visitor: Callable[[dict, str], None]):
    visitor(unit, file_id)
    for child in unit.get("contains", []):
        _walk_unit(child, file_id, visitor)


def walk_body(unit: dict, visitor: Callable[[dict], None]):
    """Walk all statements in a unit's body (flat, no recursion into sub-bodies).

    Calls ``visitor(stmt_dict)`` for each statement in the top-level
    body and in all contained subprograms.
    """
    body = unit.get("body", [])
    for stmt in body:
        visitor(stmt)
    for child in unit.get("contains", []):
        walk_body(child, visitor)


def walk_body_recursive(unit: dict, visitor: Callable[[dict], None]):
    """Walk all statements in a unit, recursing into nested bodies.

    Traverses body, then_body, else_body, and contained subprograms.
    """
    body = unit.get("body", [])
    for stmt in body:
        visitor(stmt)
        _recurse_stmt(stmt, visitor)
    for child in unit.get("contains", []):
        walk_body_recursive(child, visitor)


def _recurse_stmt(stmt: dict, visitor: Callable[[dict], None]):
    """Recurse into sub-statements of a given statement."""
    for key in ('body', 'then_body', 'else_body'):
        sub = stmt.get(key, [])
        if isinstance(sub, list):
            for s in sub:
                visitor(s)
                _recurse_stmt(s, visitor)
