"""A constant fold must not swallow the exception that says it is broken.

Round-26 audit, R26-4 (🟡).  ``TypeDeclPass._fold_int`` wrapped its call to
the constant-folding authority in ``except Exception: return None``::

    try:
        got = eval_kind_constant(value, gs)
        ...
    except Exception:
        return None

``eval_kind_constant`` already returns ``None`` for every input it cannot
resolve statically — that is its documented contract, and it guards its own
``int()``/division sites.  So the ``try`` could never fire on a legitimate
"not resolvable" input; the only thing it could swallow is a *bug*, and it
converted that bug into a silently-degraded declaration: ``_bound_resolver``
sees ``None`` and leaves the dimension bound symbolic instead of folding it.

The same fix round-19 applied to ``lower_to_cppir``'s fold (audit finding
19-6).  This module is the guard for the precedent, so the removal here is
held to the same standard: the exception must reach the caller.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir import const_expr                                    # noqa: E402
from src.hir.nodes import HirBinaryOp, HirLiteral, HirVariable    # noqa: E402
from src.passes.type_decl_pass import TypeDeclPass                # noqa: E402


class _Boom(RuntimeError):
    """Stands in for the bug the guard used to hide."""


def _literal(text: str) -> HirLiteral:
    return HirLiteral(lit_type="INTEGER", value=text)


def _boom(*_args, **_kw):
    raise _Boom("the fold is broken")


class TestFoldIntDoesNotSwallow:
    def test_a_raising_fold_reaches_the_caller(self, monkeypatch):
        """The whole point: a broken fold must not read as 'not foldable'."""
        monkeypatch.setattr(const_expr, "eval_kind_constant", _boom)
        with pytest.raises(_Boom):
            TypeDeclPass._fold_int(_literal("4"), None)

    def test_a_folding_authority_that_returns_none_is_still_fine(self,
                                                                 monkeypatch):
        """Not foldable is a normal answer, not an error."""
        monkeypatch.setattr(const_expr, "eval_kind_constant",
                            lambda *_a, **_k: None)
        assert TypeDeclPass._fold_int(_literal("4"), None) is None

    def test_a_raising_fold_behind_a_binary_op_also_reaches_the_caller(
            self, monkeypatch):
        """The guard is on the call, so nesting must not re-hide it."""
        monkeypatch.setattr(const_expr, "eval_kind_constant", _boom)
        expr = HirBinaryOp(op="+", left=HirVariable(name="n"),
                           right=_literal("1"))
        with pytest.raises(_Boom):
            TypeDeclPass._fold_int(expr, None)

    def test_the_scalar_shorthands_never_consult_the_authority(self):
        """A Python int is already folded; None/bool never fold."""
        assert TypeDeclPass._fold_int(4, None) == 4
        assert TypeDeclPass._fold_int(None, None) is None
        assert TypeDeclPass._fold_int(True, None) is None
