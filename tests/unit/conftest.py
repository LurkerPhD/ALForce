"""
Shared pytest fixtures and helpers for unit tests.

Unit tests import ``src`` directly (repo root is on sys.path when
pytest runs from the repository root).  This module provides common
token-level assertions used across lexer / parser test modules.
"""

import dataclasses
import sys
from pathlib import Path

import pytest

from alforce.cpp_ir.expressions import CppExpression, CppVariableRef

_REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(_REPO_ROOT / "src"), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def token_kinds(tokens):
    """Return just the TokenKind names of a token stream."""
    return [t.kind.name for t in tokens]


def token_values(tokens):
    """Return just the string values of a token stream."""
    return [t.value for t in tokens]


def equiv_ref_names(expr):
    """Every variable name referenced anywhere in a CppIR expression tree.

    Semantic proxy for "which storage does this EQUIVALENCE view bind to":
    walks the node structure instead of matching rendered text, so emitter
    text changes (spacing, cast spelling, address-of rendering) cannot
    break the EQUIVALENCE regression tests.
    """
    names = []
    stack = [expr]
    while stack:
        e = stack.pop()
        if e is None:
            continue
        if isinstance(e, CppVariableRef):
            names.append(e.name)
        for f in dataclasses.fields(type(e)):
            v = getattr(e, f.name)
            if isinstance(v, CppExpression):
                stack.append(v)
            elif isinstance(v, (list, tuple)):
                stack.extend(x for x in v if isinstance(x, CppExpression))
    return names


@pytest.fixture
def src_path():
    """Absolute path to the alforce package directory."""
    return Path(__file__).resolve().parents[2] / "src" / "alforce"
