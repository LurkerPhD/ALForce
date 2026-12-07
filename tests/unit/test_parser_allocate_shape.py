"""ALLOCATE shape parsing — a triplet bound list must survive parsing.

Round-20 audit finding (group E, confirmed here): `_parse_allocate_item`
collected the allocation shape with a plain ``parse_expression()`` loop.  A
Fortran ALLOCATE shape is a *subscript-triplet* list, and ``parse_expression``
has no concept of ``:`` — at the colon it returns None and the collector
`break`s, silently discarding the upper bound AND everything after it.

Measured before the fix (`ALLOCATE(c(1:3))` parsed as shape ``[1]``):

    ALLOCATE(c(1:3))        -> shape [1]          (expected [[1, 3]])
    ALLOCATE(m(0:9))        -> shape [0]          (expected [[0, 9]])
    ALLOCATE(a(1:3,2:4))    -> shape [1]          (expected [[1,3],[2,4]])
    ALLOCATE(x(1:5),y(2:6)) -> only x, shape [1]  (y dropped entirely)

No diagnostic was emitted for any of these.  MYSTRAN reaches this with a
VARIABLE upper bound — `ALLOCATE(LOGICAL_VEC(NROW1:NROW2),STAT=IERR)` in
UTIL/ALLOCATE_SPARSE_ALG.f90 — where the dropped bound plus the runtime's
1-based allocation silently writes out of range.

The authority for triplet shapes is ``_ExprMixin._parse_expression_list``,
which already returns ``[[lo, hi], ...]`` (it is what array-subscript parsing
uses).  These tests pin the parser to that authority.
"""

from __future__ import annotations

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.ast_nodes import Allocate  # noqa: E402
from alforce.lexer.lexer import tokenize  # noqa: E402
from alforce.parser.parser import FortranParser  # noqa: E402


def _allocations(src: str):
    """Parse *src* and return ``[(name, shape), ...]`` for its ALLOCATE stmts."""
    parser = FortranParser(
        tokenize(src, source_file="t.f", free_format=False), "t.f")
    ast = parser.parse()
    found = []

    def walk(node):
        if isinstance(node, Allocate):
            found.append([(a.get("name"), a.get("shape"))
                          for a in node.allocations])
        for field in getattr(node, "__dataclass_fields__", {}):
            value = getattr(node, field)
            if isinstance(value, list):
                for item in value:
                    if hasattr(item, "__dataclass_fields__"):
                        walk(item)
            elif hasattr(value, "__dataclass_fields__"):
                walk(value)

    for unit in ast:
        walk(unit)
    return found


def _flat(shape):
    """Shape as ``[[lo, hi], ...]`` with literals unwrapped to ints.

    A triplet entry is a 2- or 3-element list; a bare dimension is a node.
    """
    def unwrap(node):
        # A literal carries .value; an identifier carries .name.  Prefer the
        # node KIND over duck-typing: a Literal also has a .name-free shape
        # while an Identifier carries `value` for its raw spelling, so testing
        # `hasattr(node,'value')` first returns the UNLOWERED source text.
        from alforce.ast_nodes import Identifier, Literal
        if isinstance(node, Literal):
            return node.value
        if isinstance(node, Identifier):
            return node.name.lower()
        return getattr(node, "value", getattr(node, "name", node))

    out = []
    for dim in shape:
        if isinstance(dim, (list, tuple)):
            out.append([unwrap(x) for x in dim])
        else:
            out.append(unwrap(dim))
    return out


class TestAllocateShape:
    def test_simple_triplet_keeps_upper_bound(self):
        """``ALLOCATE(c(1:3))`` — the upper bound must not be dropped."""
        assert _flat(_allocations("      ALLOCATE(c(1:3))\n      END\n")
                     [0][0][1]) == [[1, 3]]

    def test_non_unity_lower_bound_is_kept(self):
        """``ALLOCATE(m(0:9))`` — an explicit lower bound survives too."""
        assert _flat(_allocations("      ALLOCATE(m(0:9))\n      END\n")
                     [0][0][1]) == [[0, 9]]

    def test_multi_dimension_triplets(self):
        """``ALLOCATE(a(1:3,2:4))`` — every dimension, not just the first."""
        assert _flat(_allocations("      ALLOCATE(a(1:3,2:4))\n      END\n")
                     [0][0][1]) == [[1, 3], [2, 4]]

    def test_multiple_items_all_present(self):
        """``ALLOCATE(x(1:5),y(2:6))`` — the second item must not be lost."""
        allocs = _allocations("      ALLOCATE(x(1:5),y(2:6))\n      END\n")[0]
        assert [name for name, _ in allocs] == ["x", "y"]
        assert _flat(allocs[0][1]) == [[1, 5]]
        assert _flat(allocs[1][1]) == [[2, 6]]

    def test_variable_bounds_survive(self):
        """The MYSTRAN shape: ``ALLOCATE(v(NROW1:NROW2))`` with variable ends.

        The bound nodes must be present (as identifiers), not discarded — a
        dropped upper bound plus the runtime's 1-based allocation writes out
        of range when NROW1 > 1.
        """
        allocs = _allocations(
            "      SUBROUTINE S(NROW1,NROW2)\n"
            "      ALLOCATE(V(NROW1:NROW2))\n"
            "      END\n")[0]
        shape = _flat(allocs[0][1])
        assert len(shape) == 1 and isinstance(shape[0], list), shape
        assert shape[0] == ["nrow1", "nrow2"], shape

    def test_bare_dimension_still_works(self):
        """``ALLOCATE(z(n))`` — a single expression dim is unchanged."""
        assert _flat(_allocations("      ALLOCATE(z(n))\n      END\n")
                     [0][0][1]) == ["n"]
