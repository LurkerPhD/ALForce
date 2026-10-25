"""
Program-unit scoped symbol table for alforce.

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
from dataclasses import dataclass
from typing import Any, Dict, Iterator, ItemsView, KeysView, List, Optional, Set, Tuple, ValuesView

from src.hir.nodes import HirSymbol, HirUnitKind


@dataclass(frozen=True)
class UnitContext:
    """A saved current-unit context: the unit's scope key and its host's.

    The host could be derived from the record on restore, EXCEPT for the one
    case a save/restore exists to protect: two same-named children of one
    file share a child key, so the record names one host for both and the
    other child would read a sibling's host locals.  Carrying the host in the
    context is what makes the restore exact.
    """
    unit: Optional[Tuple[str, str]]
    host: Optional[Tuple[str, str]]


def unit_scope_key(unit: object) -> Tuple[str, str]:
    """The scope key of ``unit`` — ``(file_id or "", unit_name.lower())``.

    THE constructor of the identity that ``_unit_scope``, ``_host_unit``,
    ``external_module_use`` and every host chain are keyed by.  It exists so
    that a producer and a consumer cannot disagree about the spelling: a site
    that hand-built ``(hu.file_id, name)`` (without the ``or ""``) would key
    ``(None, 'x')`` against a record registered as ``('', 'x')``, and the
    host association would collapse silently instead of failing loudly.
    """
    return ((getattr(unit, 'file_id', '') or ''),
            (getattr(unit, 'name', '') or '').lower())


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
        # Per-unit scopes are keyed by (file_id, unit_name), NOT by name
        # alone.  LAPACK ships many same-named units across files — 14
        # SUBROUTINE XERBLA, four PROGRAM DMD_TEST, cchk1..cchk6 in both
        # cblat2.f and cblat3.f — and a name-keyed map made them share one
        # dict, so a unit could read a SIBLING's declaration.  Measured:
        # BLAS's XERBLA declares CHARACTER*10 SRNAMT while EIG's declares
        # CHARACTER*32, and the BLAS one was lowered with 32 — LEN_TRIM then
        # reported 32, SRLEN = MIN(LEN_TRIM(SRNAME), 32) stopped matching,
        # and every error-exit test in the ILP64 build failed.  Same defect
        # class as R59 (expression extents) and R75 (kind selectors).
        self._unit_scope: Dict[Tuple[str, str], Dict[str, HirSymbol]] = {}
        # name → its keys in registration order.  Falls back to the first
        # for a caller that cannot supply a file id, which is exactly the
        # pre-R76 behaviour (and still correct whenever the name is unique).
        self._unit_name_keys: Dict[str, List[Tuple[str, str]]] = {}
        self._current_unit: Optional[Tuple[str, str]] = None
        self._current_unit_name: Optional[str] = None
        # The current unit's DIRECT host, as the host's own scope KEY — never
        # a bare name.  Two units may share a name (a CONTAINS child keeps its
        # file id, so two hosts of one file may each contain a child called
        # ``inner``), and a name cannot say WHICH of them encloses this one;
        # the key can, and it is what the traversal handed over at entry.
        self._current_host_key: Optional[Tuple[str, str]] = None
        # CONTAINS child → host, BOTH as scope keys ``(file_id, unit_name)``:
        # the child's key (the same identity ``_unit_scope`` uses) maps to the
        # host's key, not to the host's name.  A name-keyed map collided for
        # same-named children under different hosts (two files both containing
        # ``INNER1``): the last registration won, so the first file's child
        # followed the SECOND file's host and its host-associated reference
        # stayed untyped -> H008 (gap_same_name_contains).  This is the R76
        # defect class (see the ``_unit_scope`` note above) surviving in the
        # host record — and it survives it a second time in the record's
        # VALUE, where a host NAME resolves to the first unit registered under
        # that name, i.e. possibly another file's host.
        self._host_unit: Dict[Tuple[str, str], Tuple[str, str]] = {}
        # Whether the recorded host of a CONTAINS child is a MODULE — which
        # decides whether that child is a module procedure (linker symbol) or
        # an internal procedure (closure).  Written only by ``set_host``.
        self._host_unit_is_module: Dict[Tuple[str, str], bool] = {}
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

    def _key_for_name(self, unit_name: str,
                      file_id: str = "") -> Optional[Tuple[str, str]]:
        """The scope key identifying *unit_name*.

        Exact when a file id is supplied; the current unit's own key when the
        name IS the current unit; otherwise the first unit registered under
        the name (still correct whenever the name is unique).  Asking for a
        unit's key is the prerequisite of every per-identity question — the
        host record below and the current-unit context both need it, and a
        bare name is not an identity (same-named units across files).
        """
        low = (unit_name or "").lower()
        if not low:
            return None
        if file_id:
            key = (file_id, low)
            if key in self._unit_scope:
                return key
        if self._current_unit is not None and self._current_unit[1] == low:
            return self._current_unit
        keys = self._unit_name_keys.get(low)
        return keys[0] if keys else None

    def _bind_current_unit(self, key: Optional[Tuple[str, str]],
                           host_key: Optional[Tuple[str, str]] = None) -> None:
        """Make *key* the current unit — the ONE place the current-unit
        context (``_current_unit`` / ``_current_unit_name`` /
        ``_current_host_key``) is written.

        The scope setters (``enter_scope``, ``set_current_unit``,
        ``set_current_unit_context``) used to write those fields themselves,
        and none of them consistently wrote the host: a save/restore that
        kept only the unit key came back with the host dropped, so every
        host-association lookup AFTER it fell back to the host record and
        read a SIBLING's host (gap_same_name_contains: the child of ``HOST1``
        resolved through ``HOST2``).  Binding the whole context in one place
        is what keeps the callers from drifting apart.

        *host_key* overrides the recorded direct host when the caller knows
        it (a pass entering a CONTAINS child scope); otherwise the host is
        derived from the keyed host record.  Both are scope KEYS, never
        names: the enclosing unit's identity is which unit encloses this one,
        and a name may denote several (gap_same_named_contains_host_member_type
        — two hosts of one file each containing an ``inner``).
        """
        self._current_unit = key
        if key is None:
            self._current_unit_name = None
            self._current_host_key = None
            return
        self._current_unit_name = key[1]
        self._current_host_key = (host_key if host_key
                                  else self._host_unit.get(key))

    def enter_scope(self, unit_name: str = "",
                    file_id: str = "") -> None:
        """Push a new scope for *unit_name* of *file_id* and make it current.

        The scope is keyed by ``(file_id, unit_name)``, so same-named units in
        DIFFERENT files keep separate declaration tables.  They used to share
        one (the original design assumed unique unit names), which let a unit
        read a sibling's declaration — see the ``_unit_scope`` note in
        ``__init__`` for the measured BLAS/XERBLA failure.

        Same-named units in the SAME file still accumulate into one dict, as
        before: a ``CONTAINS`` subprogram of the same name in the same file is
        the case the old merge existed for, and its declarations must not
        replace the outer unit's.
        """
        key: Optional[Tuple[str, str]] = (
            (file_id, unit_name.lower()) if unit_name else None)
        existing = self._unit_scope.get(key) if key is not None else None
        if existing is not None:
            self._scopes.append(existing)
            self._scope_units.append(unit_name or "")
            self._bind_current_unit(key)
            return
        self._scopes.append({})
        self._scope_units.append(unit_name or "")
        if key is not None:
            self._unit_scope[key] = self._scopes[-1]
            self._unit_name_keys.setdefault(
                unit_name.lower(), []).append(key)
        self._bind_current_unit(key)

    def set_current_unit(self, unit_name: Optional[str],
                         host_key: Optional[Tuple[str, str]] = None,
                         file_id: str = "") -> None:
        """Set the current unit (used by per-unit passes / lowering).

        *file_id* selects WHICH unit when several files declare the same
        name; omitted, the first registered under that name is used (the
        pre-R76 behaviour — correct whenever the name is unique).

        *host_key* is the current unit's direct host when it is a CONTAINS
        child (host association), given as the host's own scope key.  When
        omitted, the host is derived from the keyed host record — so a caller
        that cannot name the host (or forgot to) still resolves host
        association correctly.  An explicit value is authoritative over the
        record (same-named CONTAINS children under different hosts stay
        distinct).
        """
        if unit_name:
            low = unit_name.lower()
            keys = self._unit_name_keys.get(low)
            key: Tuple[str, str] = (file_id, low)
            if keys:
                if key not in keys:
                    # The caller named a file that never registered this
                    # unit.  Fall back to the unit that DID register under
                    # this name instead of creating a second, empty scope —
                    # enter_scope is the registration authority, so a
                    # consumer that cannot pin the file (or pins it
                    # differently) must still see the collected
                    # declarations.  When the name really is ambiguous, the
                    # exact key IS present and is taken above, which is what
                    # keeps same-named units apart (R76).
                    key = keys[0]
            else:
                # Never registered (a pass switching to a unit it did not
                # collect): give it a scope so its declarations have
                # somewhere to land.
                self._unit_scope[key] = {}
                self._unit_name_keys[low] = [key]
            self._bind_current_unit(key, host_key=host_key)
        else:
            self._bind_current_unit(None)

    def set_host(self, child_key: Optional[Tuple[str, str]],
                 host_key: Optional[Tuple[str, str]],
                 host_kind: Any = None) -> None:
        """Record the host-association parent of a CONTAINS child unit.

        An internal (CONTAINS) subprogram sees its host unit's locals via
        host association: ``lookup()`` follows the child → host chain when
        the child's own scope does not answer (Fortran host association).

        Both ends are the units' ``(file_id, unit_name)`` scope KEYS — the
        same identity ``_unit_scope`` uses.  The child's name is not an
        identity (two files contain a same-named child), and neither is the
        host's: one file may host two same-named children, so the child's key
        resolves to whichever host was registered first under that name
        (gap_same_named_contains_host_member_type).  ``None`` for either end
        is ignored — an unnamed unit has no key to record against.

        *host_kind* is the host's ``HirUnitKind``, recorded because it decides
        which of two Fortran procedures a CONTAINS child IS: a MODULE's child
        is a MODULE PROCEDURE with a linker symbol of its own, every other
        host's child is an INTERNAL procedure, which exists only inside its
        host and is therefore lowered to a closure
        (``is_internal_procedure``).  Passing it here, at the one site that
        already knows both ends, is what lets that predicate read a fact
        instead of re-deriving it from the HIR.
        """
        if child_key and host_key:
            self._host_unit[child_key] = host_key
            # A MODULE or SUBMODULE host's child is a MODULE PROCEDURE with a
            # linker symbol of its own; only a program/subprogram host's child
            # is an internal procedure lowered to a closure.  A SUBMODULE
            # therefore counts here for the same reason a MODULE does — its
            # ``module procedure`` bodies are separate module procedures.
            self._host_unit_is_module[child_key] = host_kind in (
                HirUnitKind.MODULE, HirUnitKind.SUBMODULE)

    def host_chain(self, unit_name: str) -> List[Tuple[str, str]]:
        """Host-association chain of *unit_name*, as scope KEYS: the direct
        host, then that host's host, and so on (innermost host first).

        Empty for a top-level unit (no CONTAINS ancestor).  The direct host
        is the explicit ``_current_host_key`` when *unit_name* IS the current
        unit — the one record that can distinguish two same-named children of
        ONE file (their keys differ, their names do not).  Otherwise the
        keyed host record is consulted, which answers per unit IDENTITY.

        Keys, not names, for the same reason ``_unit_scope`` is keyed: a name
        denotes every unit that carries it, so a caller that switched scopes
        by name would leave the child's identity behind and read a
        same-named unit's host or locals
        (gap_same_named_contains_host_member_type — the child ``inner`` of
        ``run_a`` resolved its host as ``run_b``).

        The chain is the single authoritative host-association fact — every
        consumer (lookup, type resolution, lowering) reads it from here
        instead of re-deriving it from the HIR (single source of truth;
        AGENTS.md §5).
        """
        low = (unit_name or "").lower()
        result: List[Tuple[str, str]] = []
        seen: Set[Tuple[str, str]] = set()
        if self._current_unit is not None and self._current_unit[1] == low:
            cur = self._current_host_key
        else:
            key = self._key_for_name(low)
            cur = self._host_unit.get(key) if key else None
        while cur and cur not in seen:
            seen.add(cur)  # guard against a malformed cyclic host map
            result.append(cur)
            cur = self._host_unit.get(cur)
        return result

    def host_chain_names(self, unit_name: str) -> List[str]:
        """The host-association chain of *unit_name* as unit NAMES.

        The caller's convenience form of :meth:`host_chain`: it EXISTS for a
        reader that keys its own per-unit tables by name (an external map, a
        display string) and therefore genuinely wants the name.  Use
        :meth:`host_chain` for anything that switches scope, looks a local up
        in the host, or otherwise depends on WHICH unit the host is — a name
        denotes every unit that carries it.
        """
        return [key[1] for key in self.host_chain(unit_name)]

    def current_unit_context(self) -> UnitContext:
        """The ENTIRE current-unit context, for a caller that saves/restores it.

        A key is not the context.  ``set_current_unit(name)`` resolves a
        same-named unit to the FIRST one registered, so restoring by key alone
        moves a same-named unit's context to a sibling; and the host is not
        derivable from the key at all — the host record cannot tell two
        same-named children of ONE file apart, because it is keyed by the
        child's key, which they share.  A caller that saves only the key
        around a temporary scope switch therefore comes back with the wrong
        host and reads a SIBLING's host locals
        (gap_same_named_contains_host_member_type; the host record also
        survives a round trip through a NAME, which is the collision
        gap_same_name_contains fixed).
        """
        return UnitContext(unit=self._current_unit,
                           host=self._current_host_key)

    def set_current_unit_context(self, saved: UnitContext) -> None:
        """Restore a context returned by :meth:`current_unit_context`."""
        if saved.unit is None:
            self._bind_current_unit(None)
            return
        low = saved.unit[1]
        if saved.unit not in self._unit_name_keys.get(low, []):
            self._unit_scope[saved.unit] = {}
            self._unit_name_keys.setdefault(low, []).append(saved.unit)
        self._bind_current_unit(saved.unit, host_key=saved.host)

    def items_each_scope_keyed(
            self) -> Iterator[Tuple[Tuple[str, str], str, HirSymbol]]:
        """Like :meth:`items_each_scope`, keyed by ``(file_id, unit_name)``.

        The name alone cannot identify a scope (14 SUBROUTINE XERBLA), so a
        caller that re-enters a scope to resolve a symbol against its OWN
        unit needs the key — ``lookup_in_key`` takes it.
        """
        keys = list(self._unit_name_keys.items())
        # _scope_units and _scopes are parallel; walk the keys in the same
        # declaration order items_each_scope uses.
        ordered: List[Tuple[str, str]] = []
        for low, keys_for_name in keys:
            for k in keys_for_name:
                if k in self._unit_scope:
                    ordered.append(k)
        by_scope = {id(sc): k for k, sc in self._unit_scope.items()}
        for unit, sc in zip(self._scope_units, self._scopes):
            _k = by_scope.get(id(sc))
            if _k is None:
                continue
            for name, sym in sc.items():
                yield _k, name, sym

    def lookup_in_key(self, key: Tuple[str, str],
                      name: str) -> Optional[HirSymbol]:
        """Look *name* up in the OWN scope of the unit whose scope key is
        *key* (no host/global fallback).

        The exact-identity form of :meth:`lookup_in_unit`: a caller that
        holds a host chain key — or any other ``(file_id, unit_name)`` key —
        must not round-trip it through the name, which may denote several
        units (gap_same_named_contains_host_member_type).
        """
        sc = self._unit_scope.get(key)
        return sc.get(name.lower()) if sc else None

    def lookup_in_unit(self, unit_name: str, name: str,
                       file_id: str = "") -> Optional[HirSymbol]:
        """Look *name* up in *unit_name*'s OWN scope only (no host/global
        fallback).

        Callers that name a unit the way the SOURCE names it — a module read
        through ``use m``, where the module name is what the program names —
        pass the name; *file_id* selects which unit when several files
        declare the same name (omitted, the first registered under it).  A
        caller that holds an identity should call :meth:`lookup_in_key`
        instead: the name-only form answers from whichever same-named unit
        holds the symbol.
        """
        low_name = name.lower()
        if file_id:
            return self.lookup_in_key((file_id, unit_name.lower()), name)
        for key in self._unit_name_keys.get(unit_name.lower(), []):
            sc = self._unit_scope.get(key)
            if sc and low_name in sc:
                return sc[low_name]
        return None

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
        if self._current_unit_name:
            # Host association: an internal (CONTAINS) subprogram sees the
            # enclosing host unit's locals.  A child-local declaration
            # shadows the host's (lookup_current already returned it).  The
            # chain is walked by host KEY: switching to a host by name would
            # resolve the name to the FIRST unit carrying it — possibly
            # another file's unit, or (within one file) the wrong sibling
            # (gap_same_named_contains_host_member_type).
            for host_key in self.host_chain(self._current_unit_name):
                sym = self.lookup_in_key(host_key, low)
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
        """Lookup restricted to the current unit's scope."""
        low = name.lower()
        if self._current_unit is not None:
            sc = self._unit_scope.get(self._current_unit)
            if sc and low in sc:
                return sc[low]
        return None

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
        if self._current_unit is not None:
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
        """Declare *sym* in the current unit's scope (global if no unit)."""
        self._current_scope()[name.lower()] = sym

    def declare_global(self, name: str, sym: HirSymbol) -> None:
        """Declare *sym* in the global scope (scope 0)."""
        self._scopes[0][name.lower()] = sym

    def retract_current(self, name: str) -> None:
        """Remove a name from the current unit's scope (a no-op if absent).

        The counterpart of ``declare_current`` for a declaration that later
        evidence shows was never one — an implicit local minted for a name
        that turns out to denote a procedure (``ExprTypeResolutionPass``).
        Only the unit scope is touched: a GLOBAL symbol of the same name is a
        different entity (the procedure the name resolved to), and removing
        it would erase that.
        """
        self._current_scope().pop(name.lower(), None)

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

    def is_internal_procedure(self, name: str) -> bool:
        """Whether *name* denotes an INTERNAL (CONTAINS) procedure.

        A Fortran CONTAINS child is one of two different things, and which
        one is decided by its HOST (F2018 19.5.4 vs 11.2.2): a MODULE's child
        is a MODULE PROCEDURE — a program unit with a linker symbol of its
        own (``__mod_MOD_name``) — while every other host's child is an
        INTERNAL procedure, whose name exists only within its host and which
        this transpiler lowers to a C++ closure.  A consumer that treats an
        internal procedure as a linker symbol (taking ``&name_``) names a
        symbol nothing defines; one that treats a module procedure as a
        closure misses the address the module actually exports.

        The answer is a recorded fact, not a re-derivation: ``set_host``
        stores the host's kind at the one site that knows both ends, and this
        reads it.  A consumer must not walk the HIR's ``contains`` lists
        looking for the name (AGENTS.md rule #8) — that walk cannot tell the
        two cases apart, which is exactly the defect it would reproduce.

        Resolution is by scope key (``_key_for_name``): a name that names no
        unit answers ``False``, and with several same-named units the FIRST
        registered answers — the flat-name limitation ``_key_for_name`` and
        ``callee_signatures`` already carry.
        """
        key = self._key_for_name(name)
        if key is None:
            return False
        return key in self._host_unit and not self._host_unit_is_module.get(
            key, False)

    def is_dummy_param(self, name: str) -> bool:
        """Whether *name*, resolved here, is a dummy parameter.

        Parameter role is a symbol attribute (``is_dummy``) recorded during
        collection — the scope that holds the parameters holds them directly,
        so no sidecar parameter-name set is needed.

        Resolution is the ordinary per-unit one (``lookup``: the unit's own
        scope, then the host-association chain, then the global scope), NOT
        the unit's own scope alone.  A CONTAINS child that references a name
        its HOST declares a dummy denotes the host's dummy (F2018 19.5.4 host
        association), and the host's ``_p_<name>`` parameter slot is in scope
        inside the child's lambda — asking ``lookup_current`` answered "not a
        parameter here", which sent every consumer of this predicate down its
        non-parameter path.  Measured on a host ``procedure(iface)`` dummy
        referenced from a contained subprogram: the CALL formed a procedure
        name out of the slot name and referenced the ABI symbol ``<name>_``,
        which no module defines, while the parameter's own spelling
        (``_p_<name>``) is what exists
        (gap_contained_proc_dummy_forwarded_unresolved).

        The chain cannot over-reach: a child-local declaration shadows the
        host's (``lookup_current`` already returned it), a global procedure is
        never ``is_dummy``, and a unit that is NOT a CONTAINS child has an
        empty chain — so this stays the unit's own scope for every other
        caller.
        """
        sym = self.lookup(name)
        return sym is not None and sym.is_dummy

    def is_data_entity(self, name: str) -> bool:
        """Whether *name*, resolved here, denotes a DATA entity.

        A name denotes either an entity (a variable, an array, a named
        constant — whose VALUE the referencing unit uses) or a procedure
        (whose value is the entry point, not data).  WHICH of the two is what
        a consumer must know before it can treat a reference as a value, and
        the only place that answers it is the symbol the name RESOLVES to
        (AGENTS §8: name → attribute is the table's question).

        Resolution is the ordinary per-unit one (``lookup``: the unit's own
        scope, then the host-association chain, then the global scope), NOT
        the unit's own scope alone.  A CONTAINS child that references a name
        its HOST declares denotes the host's entity (F2018 19.5.4 host
        association) — asking ``lookup_current`` reads that reference as "no
        entity here", i.e. as a procedure, which is what handed a host
        INTEGER's address to a ``procedure(iface)`` slot
        (gap_contained_ancestor_var_actual_unwrapped).

        The procedure roles the table records are three attributes on a
        symbol — a program unit / ENTRY (``is_procedure``), an EXTERNAL
        (``is_external``), a statement function (``is_stmt_func``) — plus the
        procedure DUMMY, whose role is the (``is_dummy``,
        ``used_as_function``) pair (``is_dummy_procedure_symbol``).  A name
        with NO symbol is not a data entity either: an undeclared name
        written at a ``procedure(iface)`` dummy denotes the procedure itself
        (F2018 15.5.2.4), and a consumer that reads this as "not data" keeps
        the code-address meaning it had.
        """
        sym = self.lookup(name)
        if sym is None:
            return False
        if sym.is_procedure or sym.is_external or sym.is_stmt_func:
            return False
        # An INTRINSIC statement declares a PROCEDURE (F2018 10.1.6.3), so a
        # reference to the name written at a procedure dummy passes the entry
        # point — never a value.  Reading the declaration's symbol as data
        # left ``call sub(len, ...)`` hand a "variable" that has no type
        # (H008 on gap_dg_intrinsic_actual_4).
        if getattr(sym, 'is_intrinsic_name', False):
            return False
        # A ``PROCEDURE(iface) :: name`` declaration is NOT a data entity in
        # this sense: its value is the entry point (a code address), so a
        # reference written at a procedure dummy passes the procedure itself,
        # exactly as an undeclared name does.
        if getattr(sym, 'is_proc_pointer', False):
            return False
        return not (sym.is_dummy and getattr(sym, 'used_as_function', False))

    def is_declared_procedure(self, name: str) -> bool:
        """Whether *name* is a procedure BY ITS OWN DECLARATION here.

        Four roles say the name denotes a procedure rather than data: a
        PROGRAM UNIT / ENTRY (``is_procedure``), an EXTERNAL
        (``is_external``), a ``PROCEDURE(iface)`` DUMMY (``is_dummy`` +
        ``used_as_function``) and a PROCEDURE POINTER (``is_proc_pointer``,
        an object whose VALUE is an entry point).

        The distinction this predicate exists for: a name with NO such
        declaration that is merely CALLED is an implicit external, and the
        calling unit's implicit typing rule gives its RESULT a type.  A
        declared procedure's result type is stated by its own interface, so
        the implicit rule must never overwrite it (``pp()`` read as REAL
        where the declaration says CHARACTER(5), gap_dg_proc_ptr_23).
        """
        sym = self.lookup(name)
        if sym is None:
            return False
        return bool(getattr(sym, 'is_procedure', False)
                    or getattr(sym, 'is_external', False)
                    or getattr(sym, 'is_proc_pointer', False)
                    or bool(getattr(sym, 'proc_interface', ''))
                    or (getattr(sym, 'is_dummy', False)
                        and getattr(sym, 'used_as_function', False)))

    def is_dummy_procedure_symbol(self, name: str) -> bool:
        """Whether *name*, resolved here, is a PROCEDURE dummy.

        A procedure dummy is declared by ``procedure(iface) :: name``
        (F2018 R1512, ``symbol_collector``'s PROCEDURE branch) and carries no
        Fortran VALUE type — its declaration is a meta statement.  Its role
        is what distinguishes it from an EXTERNAL dummy: the owning scope
        records it with ``is_dummy`` (this name is one of that unit's
        dummies) and ``used_as_function`` (that unit calls it).

        Resolution is the ordinary per-unit one (``lookup``: the unit's own
        scope, then the host-association chain, then the global scope), NOT
        the unit's own scope alone.  A CONTAINS child that forwards its
        HOST's procedure dummy — legal Fortran host association, and the
        host's ``_p_<name>`` parameter is in scope inside the child's lambda
        — denotes the same entity, so it must be answered here too; the
        narrower lookup left that spelling untyped and the H008 gate then
        rejected the child unit.  The chain cannot over-reach: a global
        procedure symbol is never ``is_dummy``, and a child-local dummy
        shadows the host's.

        Consumers must NOT re-derive this from the HIR or from the
        declaration SHAPE (``var_type == 'PROCEDURE'``): the declaration is
        not in scope at the reference site, and a statement-function name or
        a CONTAINS child is ``used_as_function`` too.  The pair
        (``is_dummy``, ``used_as_function``) on the RESOLVED symbol is
        exactly "a declared dummy that its unit uses as a procedure".
        """
        sym = self.lookup(name)
        return (sym is not None and sym.is_dummy
                and getattr(sym, 'used_as_function', False))

    def current_scope_keys(self) -> List[str]:
        """Names declared in the current unit's scope (or global if none)."""
        return list(self._current_scope().keys())

    def is_intrinsic(self, name: str) -> bool:
        return name.lower() in self._intrinsics

    def is_save(self, name: str) -> bool:
        sym = self.lookup(name)
        return sym is not None and sym.is_save


def qualified_scope_name(unit: object,
                         host_key: Optional[Tuple[str, str]],
                         gs: "ScopedSymbolTable") -> str:
    """A name that identifies ``unit``'s ENTITY namespace, qualified by host.

    A bare unit name is not an identity: one file may declare two modules that
    each contain a procedure of the same spelling, and a CONTAINS child's name
    is unique only within its host (F2018 19.4).  Anything that must be
    globally unique per file — the file-scope identifier a program-unit
    constant is published under, for one — therefore cannot key on the bare
    name.

    The qualification is the host CHAIN, outermost first and joined with
    ``_`` (``fruits_get`` for ``Get`` inside ``MODULE Fruits``).  It reads
    :meth:`ScopedSymbolTable.host_chain_names`, the name form that exists for
    a reader building a display or an external identifier — ``host_chain``
    itself answers KEYS, which is what a scope switch needs and what this does
    not.  *host_key* is the caller's own record of the enclosing scope, used
    for the current unit because a name cannot distinguish two same-named
    children of one file.
    """
    parts = [(getattr(unit, 'name', '') or '').lower()]
    chain = gs.host_chain_names(parts[0]) if parts[0] else []
    if chain and host_key and host_key[1] not in chain:
        chain = [host_key[1]] + chain
    for _n in reversed(chain):
        if _n and _n not in parts:
            parts.append(_n)
    parts.reverse()
    return "_".join(p for p in parts if p)
