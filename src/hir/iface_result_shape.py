"""An interface body's RESULT declaration — the shapes a call through it needs.

F2018 15.4.3: an interface body IS the procedure's declaration.  A procedure
declared only by a body (``interface yoagly / function ugly(n) ... end``) has
no ``HirUnit`` of its own, so nothing in the symbol table states that its
result is an ARRAY, or what its extent is.  Two independent consumers need
exactly that fact:

* ``ArrayResultPass`` publishes it for LOWERING, so a call site can build the
  hidden result slot with the right shape instead of casting the address to a
  scalar-returning function pointer (measured: gap_dg_mapping_1's
  ``butt_ugly``, SIGSEGV).
* ``DeclResolutionPass`` needs it while rendering a DIMENSION BOUND: a
  specification expression may call a pure procedure (F2018 7.5.2 / 8.5.8.2),
  so ``logical :: la(size(yoagly(size(ia_ik1))))`` states its extent as a
  call.  Without the answer the bound falls outside the renderable subset and
  the array is declared ZERO-length — silently wrong, and its size then
  propagates into every extent written from it (measured: the same case's
  ``character(tricky_helper(...))`` result came out one byte wide).

Those two run in different phases (DeclResolutionPass is 15, ArrayResultPass
is 21), so neither can read the other's output.  Per AGENTS.md §8 this module
holds the single traversal and both import it rather than re-deriving it.

The parser's ``proc_result_dims`` (→ ``HirInterfaceBlock``) already carries the
converted ``HirDim`` form, so nothing here re-parses a declaration.
"""

from __future__ import annotations
from typing import Any, Dict, Iterable, List, Optional, Set

from src.hir.nodes import HirInterfaceBlock, HirUnit


def interface_result_dims(hir_units: Iterable[HirUnit],
                          ) -> Dict[str, List[Any]]:
    """``procedure name → the declared ``HirDim`` list of its ARRAY result``.

    Keyed by the SPECIFIC procedure the body declares, and — when the block
    has exactly one specific — also by the block's GENERIC name.  That second
    key is not a convenience: the call site spells the generic
    (``size(yoagly(...))``), never the specific, so registering only
    ``ugly`` left ``yoagly`` answering nothing.  A block with more than one
    specific is NOT registered under its generic: matching those needs the
    actuals' types, which is a call, not a declaration, and guessing would
    pick the wrong extent.

    Only the RESULT entity participates.  ``proc_result_dims`` is keyed by
    every entity the body declares, and R1521 leaves the result OUT of the
    dummy list, so the head's dummy names are what separates the two.
    """
    out: Dict[str, List[Any]] = {}
    for hu in hir_units or []:
        _collect_unit(hu, out)
    return out


def _collect_unit(hu: Any, out: Dict[str, List[Any]]) -> None:
    """Record every interface block in *hu* and in its contained units."""
    for stmt in getattr(hu, 'body', None) or []:
        if isinstance(stmt, HirInterfaceBlock):
            _collect_block(stmt, out)
    for child in getattr(hu, 'contains', None) or []:
        _collect_unit(child, out)


def _collect_block(stmt: HirInterfaceBlock, out: Dict[str, List[Any]]) -> None:
    """Record one interface block's ARRAY results (specifics + generic)."""
    specs = [str(s or '').lower()
             for s in (getattr(stmt, 'procedures', None) or [])]
    for proc, entities in (stmt.proc_result_dims or {}).items():
        low = (proc or '').lower()
        if not low:
            continue
        dummies = {str(n).lower()
                   for n, _attrs in (stmt.proc_params or {}).get(low, [])}
        res_dims = (entities or {}).get(low)
        if not res_dims or low in dummies:
            continue
        out.setdefault(low, list(res_dims))
        gname = (getattr(stmt, 'name', '') or '').lower()
        if (gname and gname != low and len(specs) == 1
                and specs[0] == low):
            out.setdefault(gname, list(res_dims))


def interface_result_names(hir_units: Iterable[HirUnit]) -> Set[str]:
    """The names ``interface_result_dims`` is keyed by, for a caller that
    only needs to know which references denote an ARRAY-valued procedure."""
    return set(interface_result_dims(hir_units))


def interface_generic_alias(hir_units: Iterable[HirUnit]) -> Dict[str, str]:
    """``generic name → the single specific it denotes`` for one-specific blocks.

    A call site spells the GENERIC (``size(yoagly(...))``), while every other
    table is keyed by the SPECIFIC (``interface_param_types`` holds ``ugly``'s
    dummies and nothing for ``yoagly``).  Reading a fact about the call
    therefore needs this hop, and it is the same hop
    ``interface_result_dims`` makes for its own second key — stated once here
    so the two cannot disagree about which blocks are aliasable.

    A block with more than one specific is absent: choosing among them needs
    the actuals' types, i.e. a call, never a declaration.
    """
    out: Dict[str, str] = {}
    for hu in hir_units or []:
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            gname = (getattr(stmt, 'name', '') or '').lower()
            specs = [str(s or '').lower()
                     for s in (getattr(stmt, 'procedures', None) or [])]
            if gname and len(specs) == 1 and specs[0] != gname:
                out.setdefault(gname, specs[0])
        for child in getattr(hu, 'contains', None) or []:
            out.update(interface_generic_alias([child]))
    return out


def single_result_extent(dims: Optional[List[Any]]) -> bool:
    """Whether *dims* describes a RANK-1 result — the only shape a bound asks.

    A bound is a scalar integer expression, so a rank>1 result cannot be the
    value of ``size(...)``; a caller must refuse it rather than take element 0.
    """
    return bool(dims) and len(dims or []) == 1


def defined_io_interface_specifics(hir_units: Iterable[HirUnit],
                                   ) -> Dict[str, str]:
    """``"write(formatted)" / "read(formatted)" → the specific it names``.

    DEFINED I/O has TWO declaration forms, and they live in different tables:

    * ``generic :: write(formatted) => s`` INSIDE a type definition — a
      type-bound generic, answered by ``struct_bindings``;
    * ``interface write(formatted) / module procedure s / end interface`` at
      MODULE level — a generic interface block, whose ``name`` is literally
      the generic-spec text and whose ``procedures`` list names the specific.

    A type that takes the second form declares nothing on itself, so a lookup
    that reads only ``struct_bindings`` finds no defined-I/O at all and the
    object's COMPONENTS get transferred (measured: gap_dg_dtio_4's
    ``write (10, '(dt)') more1``, whose module declares
    ``interface write(formatted)`` and which printed ``myarray`` and
    ``someinteger`` instead of calling ``user_defined_write``).

    Only blocks with exactly ONE procedure are registered: choosing among
    several needs the actual's type, which is a call, not a declaration.
    """
    out: Dict[str, str] = {}
    for hu in hir_units or []:
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            gname = (getattr(stmt, 'name', '') or '').strip().lower()
            procs = [str(p or '').lower()
                     for p in (getattr(stmt, 'procedures', None) or [])]
            if gname in ("write(formatted)", "read(formatted)",
                         "write(unformatted)", "read(unformatted)") \
                    and len(procs) == 1:
                out.setdefault(gname, procs[0])
        for child in getattr(hu, 'contains', None) or []:
            for k, v in defined_io_interface_specifics([child]).items():
                out.setdefault(k, v)
    return out
