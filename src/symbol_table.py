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
from typing import Dict, List, Optional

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

    def __init__(self):
        self._scopes: List[Dict[str, HirSymbol]] = [{}]  # index 0 = global
        self._scope_units: List[str] = [""]
        self._unit_scope: Dict[str, Dict[str, HirSymbol]] = {}
        self._current_unit: Optional[str] = None
        self._function_names: set = set()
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
        from src.ast_nodes import INTRINSIC_NAMES
        from src.intrinsics import runtime_name as _rn
        for name in INTRINSIC_NAMES:
            low = name.lower()
            self._intrinsics[low] = HirSymbol(name=low, cpp_name=_rn(name))

    # ── Scope management ──────────────────────────────────────────

    def enter_scope(self, unit_name: str = "") -> None:
        """Push a new scope for *unit_name* and make it the current unit."""
        self._scopes.append({})
        self._scope_units.append(unit_name or "")
        if unit_name:
            self._unit_scope[unit_name.lower()] = self._scopes[-1]
        self._current_unit = unit_name.lower() or self._current_unit

    def exit_scope(self) -> None:
        """Pop the current scope and restore the previous current unit."""
        if len(self._scopes) <= 1:
            return
        popped = self._scopes.pop()
        self._scope_units.pop()
        if len(self._scope_units) > 1:
            self._current_unit = self._scope_units[-1] or None
        else:
            self._current_unit = None
        # Drop the mapping if the popped scope belonged to a unit scope
        for uname, sc in list(self._unit_scope.items()):
            if sc is popped:
                del self._unit_scope[uname]

    def set_current_unit(self, unit_name: Optional[str]) -> None:
        """Set the current unit (used by per-unit passes / lowering)."""
        self._current_unit = unit_name.lower() if unit_name else None

    @property
    def current_unit(self) -> Optional[str]:
        return self._current_unit

    def register_function(self, name: str) -> None:
        """Mark *name* as a subroutine/function/ENTRY (for is_function)."""
        self._function_names.add(name.lower())

    # ── Lookup ────────────────────────────────────────────────────

    def lookup(self, name: str) -> Optional[HirSymbol]:
        """Innermost-first lookup: current unit scope, then global scope."""
        low = name.lower()
        if self._current_unit:
            sc = self._unit_scope.get(self._current_unit)
            if sc and low in sc:
                return sc[low]
        if low in self._scopes[0]:
            return self._scopes[0][low]
        return None

    def lookup_current(self, name: str) -> Optional[HirSymbol]:
        """Lookup restricted to the current unit's scope."""
        low = name.lower()
        if self._current_unit:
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
        """Declare *sym* in the current unit's scope (global if no unit)."""
        self._current_scope()[name.lower()] = sym

    def declare_global(self, name: str, sym: HirSymbol) -> None:
        """Declare *sym* in the global scope (scope 0)."""
        self._scopes[0][name.lower()] = sym

    # ── dict protocol (drop-in for the old flat dict) ─────────────

    def get(self, name, default=None):
        sym = self.lookup(name)
        if sym is not None:
            return sym
        return self.lookup_flat(name) or default

    def __getitem__(self, name):
        sym = self.get(name)
        if sym is None:
            raise KeyError(name)
        return sym

    def __contains__(self, name):
        return self.get(name) is not None

    def __setitem__(self, name, sym):
        self.declare_current(name, sym)

    def __iter__(self):
        return iter(self._merged())

    def __bool__(self):
        # A scoped table is never "empty-like": consumer guards such as
        # ``gs = ctx.global_symbols or {}`` must keep the table (not swap in a
        # plain dict) even when no symbols are registered yet.
        return True

    def __len__(self):
        return len(self._merged())

    def keys(self):
        return self._merged().keys()

    def values(self):
        return self._merged().values()

    def items(self):
        return self._merged().items()

    def items_global(self):
        """Items restricted to the global scope (scope 0)."""
        return self._scopes[0].items()

    def setdefault(self, name, default=None):
        low = name.lower()
        sc = self._current_scope()
        if low not in sc:
            sc[low] = default
        return sc[low]

    def update(self, *args, **kwargs):
        sc = self._current_scope()
        for d in args:
            for k, v in d.items():
                sc[k.lower()] = v
        for k, v in kwargs.items():
            sc[k.lower()] = v

    def pop(self, name, default=None):
        low = name.lower()
        for sc in reversed(self._scopes):
            if low in sc:
                return sc.pop(low)
        return default

    def copy(self):
        return self._merged().copy()

    def clear(self):
        self._scopes[0].clear()

    # ── Semantic queries (scoped attribute lookups) ─────────────

    def is_function(self, name) -> bool:
        return name.lower() in self._function_names

    def is_dummy_param(self, name) -> bool:
        """Whether *name* is a dummy parameter of the current unit's scope.

        Parameter role is a symbol attribute (``is_dummy``) recorded during
        collection — the current unit's scope holds its parameters directly,
        so no sidecar parameter-name set is needed.
        """
        sym = self.lookup_current(name)
        return sym is not None and sym.is_dummy

    def current_scope_keys(self):
        """Names declared in the current unit's scope (or global if none)."""
        return list(self._current_scope().keys())

    def is_intrinsic(self, name) -> bool:
        return name.lower() in self._intrinsics

    def is_save(self, name) -> bool:
        sym = self.lookup(name)
        return sym is not None and sym.is_save

    def is_common_member(self, name) -> bool:
        sym = self.lookup(name)
        return sym is not None and sym.is_common

    def resolve_type(self, name):
        sym = self.lookup(name)
        return sym.cpp_type if sym is not None else None

    def get_cpp_type(self, name):
        return self.resolve_type(name)
