"""
HIR utility functions shared across passes.

Pure functions for traversing and collecting information
from HIR trees.  No Pass state dependencies.
"""

from typing import Set


def collect_func_calls(node, result: Set[str]):
    """Recursively collect HirFunctionCall names from HIR nodes.

    Traverses HirAssignment, HirIf, HirDoLoop, and generic
    body/target/value/args attributes to find all function
    calls in an expression tree.

    Args:
        node: A HIR statement or expression node.
        result: Mutable set to accumulate function names (lowercased).
    """
    from src.hir.nodes import HirFunctionCall, HirAssignment, HirIf, HirDoLoop
    from src.ast_nodes import INTRINSIC_NAMES

    if isinstance(node, HirFunctionCall):
        if not node.is_intrinsic and node.name.upper() not in INTRINSIC_NAMES:
            result.add(node.name.lower())
    if isinstance(node, HirAssignment):
        collect_func_calls(node.target, result)
        collect_func_calls(node.value, result)
    if isinstance(node, HirIf):
        collect_func_calls(node.condition, result)
        for s in node.then_body:
            collect_func_calls(s, result)
        for s in node.else_body:
            collect_func_calls(s, result)
    if isinstance(node, HirDoLoop):
        collect_func_calls(node.start, result)
        collect_func_calls(node.end, result)
        for s in node.body:
            collect_func_calls(s, result)
    if hasattr(node, 'body') and isinstance(node.body, list):
        for s in node.body:
            collect_func_calls(s, result)
    if hasattr(node, 'target'):
        collect_func_calls(node.target, result)
    if hasattr(node, 'value'):
        collect_func_calls(node.value, result)
    if hasattr(node, 'args'):
        for a in node.args:
            collect_func_calls(a.expr if hasattr(a, 'expr') else a, result)
