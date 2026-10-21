"""The FORTRAN storage size of a declared type (F2018 12.5.6.4).

One authority, shared by every consumer that has to know how many bytes a
declared object occupies in the reference implementation rather than in C++:

* ``lowering.io_hir`` — sizing an unformatted I/O item (``IOLENGTH``);
* ``passes.lower_to_cppir`` — folding a named constant's ``STORAGE_SIZE`` /
  ``SIZEOF`` / ``C_SIZEOF`` initializer to its value (F2018 16.9.191).

It lives here because both layers read it: a Pass may not import a lowering
module, and a traversal re-implemented per consumer is how two answers to one
question start to disagree (AGENTS.md §8).

The rule is the standard's: an intrinsic occupies its kind's bytes, a
CHARACTER its length, an array its element size times its element count, and
a derived type the sum of its components — with NO padding between
components.  Reading the C++ ``sizeof`` instead would add a derived type's
alignment padding (``character(20)`` beside an ``integer`` is 24 by sum and
24 by ``sizeof``, but ``character(3)`` beside one is 7 by sum and 8 by
``sizeof``).
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Tuple

from src.pipeline_utils import try_int as _try_int


def static_storage_size(t: Any, struct_members: Optional[Mapping[str, Any]],
                        seen: Tuple[str, ...] = ()) -> Optional[int]:
    """The ForTRAN storage size of declared type *t*, or ``None``.

    ``None`` means "not a compile-time fact" — the type is not a scalar of a
    known kind, a CHARACTER of declared length, or an array/derived type all
    of whose parts are known.  A derived type that DECLARES no components (or
    only zero-sized ones) has size 0, which is the sum of its components and
    is NOT the same answer as an unknown type: ``struct_members`` must hold
    an entry for it (possibly empty), or the components are unknown and the
    answer is ``None``.
    """
    from src.cpp_ir.cpp_types import (CppArrayType, CppNamedType,
                                      CppStringType)
    if t is None:
        return None
    if isinstance(t, CppStringType):
        if t.deferred or not t.length:
            return None
        return int(t.length)
    if isinstance(t, CppNamedType):
        key = t.name.lower()
        if key in seen:
            return None
        members_table = struct_members or {}
        if key not in members_table:
            # The type is not declared in this conversion at all — its
            # components are unknown, which is NOT the same answer as a type
            # that declares none.
            return None
        total = 0
        for mtype, extents in (members_table.get(key) or {}).values():
            elem = static_storage_size(mtype, struct_members, seen + (key,))
            if elem is None:
                return None
            count = 1
            for e in (extents or []):
                n = _try_int(e)
                if n is None:
                    return None
                count *= n
            total += elem * count
        return total
    if isinstance(t, CppArrayType):
        elem = static_storage_size(t.element_type, struct_members, seen)
        if elem is None:
            return None
        count = 1
        for e in (t.extents or []):
            n = _try_int(e)
            if n is None:
                return None
            count *= n
        return elem * count
    size = getattr(t, 'size', 0) or 0
    return int(size) if size > 0 else None


def inquiry_storage_value(name: str, t: Any,
                          struct_members: Optional[Mapping[str, Any]]
                          ) -> Optional[int]:
    """The value of ``STORAGE_SIZE`` / ``SIZEOF`` / ``C_SIZEOF`` over type *t*.

    *name* is the upper-case intrinsic spelling.  STORAGE_SIZE counts BITS of
    one ELEMENT (F2018 16.9.191 — an array argument's element, not the whole
    array); the other two count bytes of the object.  ``None`` when the
    intrinsic is not one of the three or the size is not a static fact.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    if name not in ("STORAGE_SIZE", "SIZEOF", "C_SIZEOF"):
        return None
    if isinstance(t, CppArrayType):
        t = t.element_type
    size = static_storage_size(t, struct_members)
    if size is None:
        return None
    return size * 8 if name == "STORAGE_SIZE" else size
