"""
Program-unit scoped symbol table for deepf2c.

Fortran variables are program-unit scoped: a variable declared inside one
subroutine/function/program is invisible to (and must not affect) another
unit that happens to use the same name.  This table models that: scope 0 is
global (cross-unit entities — subroutine/function/ENTRY names, COMMON
members, EXTERNAL, intrinsics), and every program unit gets its own scope.
``lookup()`` is innermost-first: current unit's scope, then the global scope.

Storage object is ``HirSymbol`` — the same object type the lowering layer
consumes — so read sites need no type conversion.  The dict protocol is
implemented for drop-in compatibility with the previous flat
``ctx.global_symbols`` dict (``get`` / ``[]`` / ``in`` / ``items()`` ...).
"""

from __future__ import annotations
from typing import Dict, Iterator, ItemsView, KeysView, List, Optional, Set, Tuple, ValuesView

from src.hir.nodes import HirSymbol


class ScopedSymbolTable:
    """Program-unit scoped symbol table over ``HirSymbol`` objects.

    * Scope 0 is the global scope: subroutine/function/ENTRY names, COMMON
      members, EXTERNAL-declared names and intrinsics.
    * Every program unit gets its own scope (``enter_scope(unit_name)``).
    * ``lookup()`` / ``get()`` resolve innermost-first: the current unit's
      scope, then the global scope.  ``get()`` falls back to the merged
      (flat) view for read sites that do not set a current unit, preserving
      pre-existing behaviour.
    """

    def __init__(self) -> None:
        self._scopes: List[Dict[str, HirSymbol]] = [{}]  # index 0 = global
        self._scope_units: List[str] = [""]
        self._unit_scope: Dict[str, Dict[str, HirSymbol]] = {}
        # (file_id, unit_name) → that unit's OWN scope.
        #
        # A unit NAME is not unique across a corpus, and ``_unit_scope`` (keyed
        # by name alone) is deliberately MERGED when two units share one (see
        # ``enter_scope``).  The merge is right for the existence question —
        # a same-named unit's declarations must not REPLACE the first unit's,
        # or the first host's locals vanish from the shared dict — but it is
        # wrong for a TYPE question: with one shared dict a lookup reaches
        # across, which is what let `cblat1.f`'s scalar `SA` resolve to
        # `sblat1.f`'s `SA(10)` (four files define ``SUBROUTINE CHECK1``) and
        # emit ``sa.data()`` on a float:
        #
        #     cblat1.cpp:356: error: request for member 'data' in 'sa',
        #       which is of non-class type 'f2c_r4' {aka 'float'}
        #
        # Measured in benchmarks/lapack: 102 cross-file duplicate unit names
        # (``xerbla`` in 9 files, ``header``/``check1``/``check2``/``stest``/
        # ``itest1`` in 8 each) — the 24 isomorphic ``?blat?`` drivers make
        # this the densest place the "names are unique" assumption breaks.
        #
        # So the table keeps BOTH: the merged name-keyed view (unchanged, for
        # callers that supply no file) and this per-(file, name) view for
        # callers that do.  Populated together in ``enter_scope``.
        self._qualified_unit_scope: Dict[Tuple[str, str], Dict[str, HirSymbol]] = {}
        self._current_unit: Optional[str] = None
        self._current_unit_file: Optional[str] = None  # current unit's file_id
        # The current unit's OWN scope dict (the (file, name) entry), or None
        # when the caller could not name a file — then reads fall back to the
        # merged, name-keyed view.  Set by enter_scope / set_current_unit.
        self._own_scope: Optional[Dict[str, HirSymbol]] = None
        # The name-keyed MERGED scope for the current unit (the union across
        # every file that defines a unit of this name).  Declarations are
        # written to BOTH it and ``_own_scope`` when they differ, so the
        # existence view (host-association lookups, H007) stays complete while
        # the type view stays file-correct.
        self._merged_scope: Optional[Dict[str, HirSymbol]] = None
        self._current_host: Optional[str] = None  # current unit's direct host
        self._host_unit: Dict[str, str] = {}  # CONTAINS child unit → host unit
        self._intrinsics: Dict[str, HirSymbol] = {}
        self._load_intrinsics()

    # ── Intrinsics ────────────────────────────────────────────────

    def _load_intrinsics(self) -> None:
        """Pre-load Fortran intrinsic names for ``is_intrinsic()``.

        Kept out of the scope dicts on purpose: the intrinsic runtime names
        (e.g. ``f2c::abs``) must not leak into ``get()`` results, which the
        lowering layer reads for variables/functions.  ``is_intrinsic()``
        consults this table instead.
        """
        from src.intrinsics import INTRINSIC_NAMES
        from src.intrinsics import runtime_name as _rn
        for name in INTRINSIC_NAMES:
            low = name.lower()
            self._intrinsics[low] = HirSymbol(name=low, cpp_name=_rn(name))

    # ── Scope management ──────────────────────────────────────────

    def enter_scope(self, unit_name: str = "",
                    file_id: Optional[str] = None) -> None:
        """Push a new scope for *unit_name* and make it the current unit.

        The per-unit scope dict keyed by the unit NAME alone is MERGED when two
        units share a name (MYSTRAN has three CONTAINS ``GET_MAX_MIN_ABS`` in
        different host units; a second registration must not REPLACE the first
        unit's scope or the first host's local declarations — e.g. its ``ll`` —
        vanish from the shared dict and H007 reports them unresolved).  That
        merge answers "does this name exist anywhere" and is kept unchanged.

        *file_id*, when the caller knows it, ALSO records this unit's own
        scope under ``(file_id, unit_name)``.  Same-named units then resolve
        precisely for callers that name their file (``set_current_unit(...,
        file_id=...)``), while callers that cannot keep today's merged
        behaviour via the fallback in ``lookup_current``.  A merged dict is
        one shared object, so without this a lookup reaches across files — see
        ``_qualified_unit_scope``.
        """
        name = unit_name.lower() if unit_name else ""
        merged = self._unit_scope.get(name) if name else None
        if merged is None:
            merged = {}
            if name:
                self._unit_scope[name] = merged
        self._scopes.append(merged)
        self._scope_units.append(unit_name or "")
        if name and file_id is not None:
            key = (file_id, name)
            own = self._qualified_unit_scope.get(key)
            if own is None:
                own = {}
                self._qualified_unit_scope[key] = own
        else:
            own = None
        self._own_scope = own
        self._merged_scope = merged
        self._current_unit = name or self._current_unit
        self._current_unit_file = file_id if file_id is not None \
            else self._current_unit_file


    def set_current_unit(self, unit_name: Optional[str],
                         host_name: Optional[str] = None,
                         file_id: Optional[str] = None) -> None:
        """Set the current unit (used by per-unit passes / lowering).

        *host_name* is the current unit's direct host when it is a CONTAINS
        child (host association).  It is authoritative over the registered
        child→host map: same-named CONTAINS children under different hosts
        (e.g. two units both containing ``INNER1``) would overwrite each
        other in the name-keyed map, so the lowering/pass that ENTERS the
        child scope supplies the real host explicitly.
        """
        self._current_unit = unit_name.lower() if unit_name else None
        self._current_host = host_name.lower() if host_name else None
        # This unit's own scope, when both its name and its file are known —
        # see _qualified_unit_scope.  Absent (None) means "fall back to the
        # merged, name-keyed view", which is today's behaviour.
        self._current_unit_file = file_id if file_id is not None else None
        self._merged_scope = (self._unit_scope.get(self._current_unit)
                              if self._current_unit else None)
        self._own_scope = (
            self._qualified_unit_scope.get((file_id, self._current_unit))
            if (file_id and self._current_unit) else None)

    def set_host(self, child_name: str, host_name: str) -> None:
        """Record the host-association parent of a CONTAINS child unit.

        An internal (CONTAINS) subprogram sees its host unit's locals via
        host association: ``lookup()`` follows the child → host chain when
        the child's own scope does not answer (Fortran host association).
        """
        if child_name and host_name:
            self._host_unit[child_name.lower()] = host_name.lower()

    def host_chain_names(self, unit_name: str) -> List[str]:
        """Host-association chain of the current context's *unit_name*: the
        direct host, then that host's host, and so on (innermost host first).

        Empty for a top-level unit (no CONTAINS ancestor).  The direct host
        is the explicit ``_current_host`` when the caller entered a CONTAINS
        child scope with ``set_current_unit(..., host_name=...)`` — the
        authoritative record for same-named children under different hosts
        (a name-keyed child→host map would overwrite).  Otherwise it falls
        back to the registered child→host map.

        The chain is the single authoritative host-association fact — every
        consumer (lookup, type resolution, ...) reads it from here instead
        of re-deriving it from the HIR (single source of truth; AGENTS.md §5).
        """
        result: List[str] = []
        seen: Set[str] = set()
        cur = self._current_host or self._host_unit.get(unit_name.lower())
        while cur and cur not in seen:
            seen.add(cur)  # guard against a malformed cyclic host map
            result.append(cur)
            cur = self._host_unit.get(cur)
        return result

    def lookup_in_unit(self, unit_name: str, name: str) -> Optional[HirSymbol]:
        """Look *name* up in *unit_name*'s OWN scope only (no host/global
        fallback).

        Host-association consumers read a host's locals through this
        accessor instead of switching the current unit.
        """
        sc = self._unit_scope.get(unit_name.lower())
        return sc.get(name.lower()) if sc else None

    def register_function(self, name: str) -> None:
        """Mark *name* as a subroutine/function/ENTRY.

        Records the procedure role directly on the global-scope symbol
        (``is_procedure``) — no separate name collection.
        """
        low = name.lower()
        glob = self._scopes[0].get(low)
        if glob is None:
            self._scopes[0][low] = HirSymbol(name=low, cpp_name=low, is_procedure=True)
        else:
            glob.is_procedure = True

    # ── Lookup ────────────────────────────────────────────────────

    def lookup(self, name: str) -> Optional[HirSymbol]:
        """Per-unit name resolution.

        When a current unit is set: the unit's own scope first, then the
        global scope EXCLUDING pure COMMON members.  A cross-unit COMMON
        member is storage layout, not a resolution entity — a unit-local
        variable that shares its name (e.g. an implicit scalar ``i`` vs
        another file's ``COMMON /X/ I(100)``) must NOT resolve to it (the
        recurring scope-pollution class; AGENTS.md §5 — the unit's own
        declarations are the semantic authority).  A name that is BOTH a
        COMMON member and a global procedure (e.g. ``FUNCTION AI`` in one
        unit and ``COMMON /BLK1/ ... AI`` in another) resolves by its
        procedure identity — the COMMON registration must not shadow the
        procedure (NASTRAN mis/ai.f, audit gate H007).  Non-COMMON globals
        (procedures, module variables, Cray pointers) stay visible: they are
        legitimately cross-unit.

        A CONTAINS child unit additionally resolves through the
        host-association chain: the child's own scope, then each enclosing
        host's scope (innermost host first), then the global scope — an
        internal subprogram sees its host unit's locals (Fortran host
        association).  The host chain keeps the same COMMON-member
        exclusion as the global scope (storage layout, not resolution
        entities).

        With no current unit set (layout / cross-unit passes), returns the
        raw global scope.
        """
        local = self.lookup_current(name)
        if local is not None:
            return local
        low = name.lower()
        if self._current_unit:
            # Host association: an internal (CONTAINS) subprogram sees the
            # enclosing host unit's locals.  A child-local declaration
            # shadows the host's (lookup_current already returned it).
            for host_name in self.host_chain_names(self._current_unit):
                sym = self.lookup_in_unit(host_name, low)
                if sym is not None and not (sym.is_common
                                            and not sym.is_procedure):
                    return sym
            sym = self._scopes[0].get(low)
            if sym is not None and not (sym.is_common
                                        and not sym.is_procedure):
                return sym
            return None
        return self._scopes[0].get(low)

    def lookup_current(self, name: str) -> Optional[HirSymbol]:
        """Lookup restricted to the current unit's OWN scope.

        When the caller named a file (``set_current_unit(..., file_id=...)``),
        this reads the unit's own dict — so a same-named unit in another file
        cannot answer.  Otherwise it falls back to the merged name-keyed view
        (today's behaviour), since a name-only key cannot distinguish them.
        """
        low = name.lower()
        sym = self._own_scope.get(low) if self._own_scope is not None else None
        if sym is not None:
            return sym
        if self._current_unit:
            sc = self._unit_scope.get(self._current_unit)
            if sc and low in sc:
                return sc[low]
        return None

    def lookup_own(self, name: str) -> Optional[HirSymbol]:
        """Look *name* up in the current unit's OWN (file-qualified) scope only.

        This is the predicate a DECLARATION asks: "is this already declared in
        my unit's own scope?"  It must not be ``lookup_current``, which is an
        overlay that also sees the merged, name-keyed scope — a declaration
        gated on that finds a SAME-NAMED unit in another file and then skips
        declaring into its own scope, leaving the own scope empty for every
        unit whose name repeats (``?blat?``'s ``CHECK1`` ×8, measured).  The
        two callers that gate a ``declare_current`` on this test are in
        ``symbol_collector`` (local declarations and COMMON members).

        Falls back to the merged view when no file is known, so a caller
        without a file_id keeps the historical single-dict behaviour.
        """
        if self._own_scope is not None:
            return self._own_scope.get(name.lower())
        return self.lookup_current(name)

    def lookup_global(self, name: str) -> Optional[HirSymbol]:
        """Lookup restricted to the global scope (scope 0)."""
        return self._scopes[0].get(name.lower())

    def lookup_flat(self, name: str) -> Optional[HirSymbol]:
        """Lookup over the merged view of all scopes (pre-scope behaviour)."""
        low = name.lower()
        for sc in reversed(self._scopes):
            if low in sc:
                return sc[low]
        return None

    def _current_scope(self) -> Dict[str, HirSymbol]:
        if self._own_scope is not None:
            return self._own_scope
        if self._merged_scope is not None:
            return self._merged_scope
        if self._current_unit:
            sc = self._unit_scope.get(self._current_unit)
            if sc is not None:
                return sc
        return self._scopes[0]

    def _merged(self) -> Dict[str, HirSymbol]:
        merged: Dict[str, HirSymbol] = {}
        for sc in self._scopes:
            merged.update(sc)
        return merged

    # ── Declaration ───────────────────────────────────────────────

    def declare_current(self, name: str, sym: HirSymbol) -> None:
        """Declare *sym* in the current unit's scope (global if no unit).

        When the unit is file-qualified, the declaration goes into BOTH the
        unit's own scope and the name-keyed merged one.  Two views, two
        questions: the merged scope answers "is this name declared anywhere
        under this unit name" (host association, the H007 existence check),
        while the own scope answers "what is it HERE" — the one a lookup that
        knows its file must get, or a same-named unit in another file answers
        for it (the ``sa.data()`` defect).
        """
        low = name.lower()
        own = self._own_scope
        merged = self._merged_scope
        if own is not None:
            own[low] = sym
            if merged is not None and merged is not own:
                merged[low] = sym
            return
        self._current_scope()[low] = sym

    def declare_global(self, name: str, sym: HirSymbol) -> None:
        """Declare *sym* in the global scope (scope 0)."""
        self._scopes[0][name.lower()] = sym

    # ── dict protocol (drop-in for the old flat dict) ─────────────

    def get(self, name: str, default: Optional[HirSymbol] = None) -> Optional[HirSymbol]:
        """Dict-protocol get — per-unit resolution.

        Same semantics as ``lookup()`` (unit scope, then non-COMMON global).
        No flat cross-unit fallback: a unit-local name must never resolve to
        another unit's local variable (the scope-pollution vector; AGENTS.md
        §5 — the unit's own declarations are the semantic authority).
        Cross-unit structural reads wanting COMMON members call
        ``lookup_flat()`` / ``lookup_global()`` explicitly.
        """
        sym = self.lookup(name)
        if sym is not None:
            return sym
        return default

    def __getitem__(self, name: str) -> HirSymbol:
        sym = self.get(name)
        if sym is None:
            raise KeyError(name)
        return sym

    def __contains__(self, name: str) -> bool:
        return self.get(name) is not None

    def __setitem__(self, name: str, sym: HirSymbol) -> None:
        self.declare_current(name, sym)

    def __iter__(self) -> Iterator[str]:
        return iter(self._merged())

    def __bool__(self) -> bool:
        # A scoped table is never "empty-like": consumer guards such as
        # ``gs = ctx.global_symbols or {}`` must keep the table (not swap in a
        # plain dict) even when no symbols are registered yet.  Truthiness
        # must stay O(1) — routing it through __len__/_merged() rebuilds the
        # flat view at every hot guard site (quadratic over thousands of
        # units; regression from commit 39fff565 removing __bool__).
        return True

    def __len__(self) -> int:
        return len(self._merged())

    def keys(self) -> KeysView[str]:
        return self._merged().keys()

    def values(self) -> ValuesView[HirSymbol]:
        return self._merged().values()

    def items(self) -> ItemsView[str, HirSymbol]:
        return self._merged().items()

    def items_global(self) -> ItemsView[str, HirSymbol]:
        """Items restricted to the global scope (scope 0)."""
        return self._scopes[0].items()

    def items_each_scope(self) -> Iterator[Tuple[str, str, HirSymbol]]:
        """Yield ``(unit_name, name, sym)`` for every symbol in every scope.

        Scope order is global first, then each program unit's scope in
        declaration order.  Unlike ``items()`` (a merged, deduplicated view),
        a name declared in several program units appears once per scope with
        that scope's own ``HirSymbol``.  Callers should pair each scope with
        ``set_current_unit(unit_name)`` so ``lookup``-based helpers resolve
        against the symbol's own program unit.
        """
        for unit, sc in zip(self._scope_units, self._scopes):
            for name, sym in sc.items():
                yield unit, name, sym

    def setdefault(self, name: str,
                   default: Optional[HirSymbol] = None
                   ) -> Optional[HirSymbol]:
        """Dict-style ``setdefault`` over the current scope.

        Only a real symbol is stored: the scope is ``Dict[str, HirSymbol]``
        and every consumer iterates it expecting symbols (``items()`` /
        ``all_scopes()`` read attributes straight off each value), so a
        ``None`` entry would be a present key that crashes on the next
        iteration.  A caller that passes no default therefore records
        nothing and gets ``None`` back — the same answer a lookup of an
        unrecorded name gives.
        """
        low = name.lower()
        sc = self._current_scope()
        if low in sc:
            return sc[low]
        if default is not None:
            sc[low] = default
        return default

    def update(self, *args: Dict[str, HirSymbol],
               **kwargs: HirSymbol) -> None:
        sc = self._current_scope()
        for d in args:
            for k, v in d.items():
                sc[k.lower()] = v
        for k, v in kwargs.items():
            sc[k.lower()] = v

    def pop(self, name: str, default: Optional[HirSymbol] = None) -> Optional[HirSymbol]:
        low = name.lower()
        for sc in reversed(self._scopes):
            if low in sc:
                return sc.pop(low)
        return default

    def copy(self) -> Dict[str, HirSymbol]:
        return self._merged().copy()

    def clear(self) -> None:
        self._scopes[0].clear()

    # ── Semantic queries (scoped attribute lookups) ─────────────

    def is_function(self, name: str) -> bool:
        """Whether *name* is a program unit or ENTRY point (global scope)."""
        glob = self._scopes[0].get(name.lower())
        return glob is not None and glob.is_procedure

    def is_procedure(self, name: str) -> bool:
        """Whether *name* is a procedure anywhere in the project.

        Covers program units and ENTRY points (global-scope ``is_procedure``
        symbols) plus EXTERNAL-declared names (global-scope ``is_external``).
        This is the scoped symbol table's answer to "is this a function name"
        — callers must NOT re-scan the HIR to recompute a project-wide
        unit-name set.
        """
        low = name.lower()
        glob = self._scopes[0].get(low)
        return glob is not None and (glob.is_procedure or glob.is_external)

    def procedure_names(self) -> Set[str]:
        """All registered procedure names (program units + ENTRY points)."""
        return {n for n, s in self._scopes[0].items() if s.is_procedure}

    def is_dummy_param(self, name: str) -> bool:
        """Whether *name* is a dummy parameter of the current unit's scope.

        Parameter role is a symbol attribute (``is_dummy``) recorded during
        collection — the current unit's scope holds its parameters directly,
        so no sidecar parameter-name set is needed.
        """
        sym = self.lookup_current(name)
        return sym is not None and sym.is_dummy

    def current_scope_keys(self) -> List[str]:
        """Names declared in the current unit's scope (or global if none)."""
        return list(self._current_scope().keys())

    def is_intrinsic(self, name: str) -> bool:
        return name.lower() in self._intrinsics

    def is_save(self, name: str) -> bool:
        sym = self.lookup(name)
        return sym is not None and sym.is_save
