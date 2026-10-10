"""USE association — single source of truth for what a USE statement imports.

Use association (F2018 11.2.2) has two halves and a transitivity rule, and
more than one layer must answer them the same way:

* ``use_imports_name``  — does this USE statement import the entity a used
  module makes accessible under a given name?  (An ``ONLY:`` list limits the
  import to the listed/renamed originals; a bare USE imports every public
  name.)
* ``use_local_name``    — under what name does it bind here?  (A rename pair
  ``local => use-name`` rebinds it; otherwise the name is imported unchanged.)
* ``var_visibility``    — how is a module entity's PRIVATE/PUBLIC visibility
  resolved from its attributes and the module's name lists / default?

``ModuleUsePass`` is the pass that populates the module/visibility structures,
but the RULES above are not pass-private: the generic-interface resolution
needs the very same answer to decide which generic interface names a unit can
actually see through a (transitive) USE chain, and it must not answer them
differently.  They live here for the same reason the type-bound dispatch rule
lives in ``bindings.py`` and the unit-PARAMETER walk lives in ``params.py``
(AGENTS.md §8).

``module_visible_generics`` is the transitive walk itself: the generic
interface names a module offers, honouring ONLY/rename and the declaring
module's visibility at every hop.  It is memoized on the caller's ``memo`` so
a module graph with many diamond-shaped re-export paths is walked once.  A
USE cycle (invalid Fortran, reported separately as W040) degrades to an
incomplete answer rather than recursing — and a module whose walk hit a cycle
is NOT memoized, so the degradation does not spread to an unrelated consumer
that reaches it by a different path.
"""

from __future__ import annotations
from typing import Dict, Optional, Set, Tuple

from src.hir import branch_scope
from src.hir.nodes import HirInterfaceBlock, HirUnit, HirUseStmt


def use_imports_name(use: HirUseStmt, name: str) -> bool:
    """True when a USE statement makes *name* accessible in the using unit.

    *name* is the name the USED module makes the entity accessible by — the
    module's own export-set key, which is how use association names it
    (F2018 8.4.1.2).  For an ``ONLY:`` list only the listed/renamed original
    names are imported; without ``ONLY`` every public name is imported.
    PRIVATE visibility is resolved upstream, when a module's export set is
    assembled — an export set never contains a PRIVATE entity, so a bare
    ``USE`` cannot import one.
    """
    rename_pairs = getattr(use, 'rename_pairs', []) or []
    only_flag = getattr(use, 'only_flag', False)
    if only_flag:
        return name in {orig.lower() for (_local, orig) in rename_pairs}
    return True


def use_local_name(use: HirUseStmt, accessible: str) -> str:
    """The name *use* imports the module entity *accessible* under.

    A rename pair (``local => use-name``) rebinds it to *local*; without one
    the accessible name is imported unchanged.  This is the "renaming half" of
    use association (F2018 11.2.2), kept beside ``use_imports_name`` (the "is
    it imported at all" half) so the two questions read the same pair table
    the same way.
    """
    for _local, _orig in (getattr(use, 'rename_pairs', []) or []):
        if (_orig or "").lower() == accessible:
            return (_local or accessible).lower()
    return accessible


def var_visibility(name: str, is_private: bool, is_public: bool,
                   default_private: bool, explicit_public: Set[str],
                   explicit_private: Set[str]) -> str:
    """Resolve one module entity's PRIVATE/PUBLIC visibility.

    Single semantic authority for module visibility (shared by the
    converted-module HIR path and the external-module AST path): a
    PRIVATE/PUBLIC attribute on the declaration wins, then an explicit
    ``private ::`` / ``public ::`` name list, then the module default (bare
    ``private``/``public`` statement).
    """
    if is_private:
        return "private"
    if is_public:
        return "public"
    if name in explicit_private:
        return "private"
    if name in explicit_public:
        return "public"
    return "private" if default_private else "public"


def name_is_public(mod: HirUnit, name: str) -> bool:
    """Is *name* part of *mod*'s public surface (own or re-exported)?

    A module's ``PRIVATE`` statement covers everything it declares AND
    everything it imports (F2018 8.4.1.2), so a bare ``private`` facade
    re-exports nothing.
    """
    return var_visibility(
        name, False, False, bool(getattr(mod, 'private_default', False)),
        {n.lower() for n in getattr(mod, 'public_names', [])},
        {n.lower() for n in getattr(mod, 'private_names', [])}) == "public"


def module_generic_specifics(mod: HirUnit) -> Dict[str, Set[str]]:
    """A module's OWN generic interfaces: name → its specific procedure names.

    The module's INTERFACE block is the authority for which specifics a generic
    it DECLARES names.  Reading that list from ``interface_map`` instead is
    lossy: that map is flat and last-writer-wins, so two modules declaring a
    generic under the same spelling collapse to one entry, and a caller would
    then bind a specific from a module it never USEd.
    """
    out: Dict[str, Set[str]] = {}
    for stmt in getattr(mod, 'body', []) or []:
        if not branch_scope.is_compiled(stmt):
            continue
        if isinstance(stmt, HirInterfaceBlock) and stmt.name and stmt.procedures:
            out[stmt.name.lower()] = {p.lower() for p in stmt.procedures}
    return out


def module_use_closure(mname: str, modules_by_name: Dict[str, HirUnit],
                       memo: Optional[Dict[str, Set[str]]] = None,
                       _visiting: Optional[Set[str]] = None) -> Set[str]:
    """Module names reachable from *mname* through USE, *mname* included.

    A name with no module in the conversion (native Fortran) is included but is
    a leaf.  *memo* is owned by the caller, so the graph is summarized once per
    run and a unit's closure is the union of its direct targets' closures — the
    per-unit cost is O(direct targets), independent of the closure's size.
    *_visiting* breaks a USE cycle.  The closure over-approximates under a
    cycle (it may include a module reachable only through the cut edge); it
    feeds a FILTER (which specifics may match) where extra reach is the
    conservative direction, unlike ``module_visible_generics``, which must be
    exact.
    """
    if memo is None:
        memo = {}
    if mname in memo:
        return memo[mname]
    if _visiting is None:
        _visiting = set()
    if mname in _visiting or mname not in modules_by_name:
        return {mname}
    _visiting.add(mname)
    closure: Set[str] = {mname}
    for stmt in getattr(modules_by_name[mname], 'body', []) or []:
        if isinstance(stmt, HirUseStmt) and stmt.module_name:
            closure |= module_use_closure(stmt.module_name.lower(),
                                          modules_by_name, memo, _visiting)
    _visiting.discard(mname)
    memo[mname] = closure
    return closure


def module_visible_generics(
        mname: str, modules_by_name: Dict[str, HirUnit],
        memo: Optional[Dict[str, Dict[str, Set[str]]]] = None,
        _visiting: Optional[Set[str]] = None,
        ) -> Tuple[Dict[str, Set[str]], bool]:
    """Generic interfaces module *mname* offers, as spelling → specific names.

    Its own PUBLIC INTERFACE blocks plus everything it re-exports via USE,
    filtered by *mname*'s own USE statements and its own visibility at every
    hop (F2018 11.2.2 / 19.3.1) — the transitive walk that makes a generic
    declared behind an intermediate facade resolvable.

    Returns ``(exports, cyclic)``.  *cyclic* is ``True`` when the walk was cut
    by a USE cycle (invalid Fortran, separately reported W040): the caller must
    then treat the answer as degraded and — crucially — the result is NOT
    memoized, because the same module reached later by a NON-cyclic path would
    otherwise inherit the truncation and lose names that are genuinely visible
    to it.  *memo* is owned by the caller so a clean walk happens once per run.
    """
    if memo is None:
        memo = {}
    if mname in memo:
        return memo[mname], False
    mod = modules_by_name.get(mname)
    if mod is None:
        return {}, False  # unknown module (native Fortran): nothing to resolve
    if _visiting is None:
        _visiting = set()
    if mname in _visiting:
        return {}, True  # USE cycle → degrade, do not recurse

    result: Dict[str, Set[str]] = {}
    cyclic = False
    # Own PUBLIC declarations first, so a module's own generic hides a
    # same-named one it imports (the ``_build_converted_module_exports``
    # precedence).
    for name, specifics in module_generic_specifics(mod).items():
        if name_is_public(mod, name):
            result[name] = specifics
    # Re-exports, gated on BOTH the receiving module making the name public
    # (a bare ``private`` facade re-exports nothing, F2018 8.4.1.2) and its
    # USE statement importing it.
    _visiting.add(mname)
    for stmt in getattr(mod, 'body', []) or []:
        if not (isinstance(stmt, HirUseStmt) and stmt.module_name):
            continue
        sub, sub_cyclic = module_visible_generics(
            stmt.module_name.lower(), modules_by_name, memo, _visiting)
        cyclic = cyclic or sub_cyclic
        for acc, specifics in sub.items():
            if use_imports_name(stmt, acc) \
                    and name_is_public(mod, use_local_name(stmt, acc)):
                result.setdefault(use_local_name(stmt, acc), specifics)
    _visiting.discard(mname)

    if not cyclic:
        memo[mname] = result
    return result, cyclic

