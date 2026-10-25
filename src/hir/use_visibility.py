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
from typing import Any, Dict, Optional, Set, Tuple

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


def use_local_names(use: HirUseStmt, accessible: str) -> list:
    """Every name *use* imports the module entity *accessible* under.

    A rename pair (``local => use-name``) rebinds it to *local*; without one
    the accessible name is imported unchanged.  There may be SEVERAL locals
    for one accessible name — ``use a, only: operator(.my.)=>operator(.op.),
    operator(.ops.)=>operator(.op.)`` binds two extra spellings of the same
    generic (F2018 11.2.2 permits it, and gap_dg_use_10 writes it) — so the
    answer is a LIST, not one name.  The accessible name itself is included
    when the list merely repeats or renames it away from an identity entry.
    """
    locals_ = [(local_ or accessible).lower()
               for (local_, orig) in (getattr(use, 'rename_pairs', []) or [])
               if (orig or "").lower() == accessible]
    if not locals_:
        return [accessible]
    if any(local == accessible for local in locals_):
        locals_.insert(0, accessible)
    return list(dict.fromkeys(locals_))


def use_local_name(use: HirUseStmt, accessible: str) -> str:
    """The primary name *use* imports the module entity *accessible* under.

    Kept for callers that answer one question about one name; the full set
    is ``use_local_names`` (a USE may bind several locals to one entity).
    """
    return use_local_names(use, accessible)[0]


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

    A derived type's own type statement states its access the same way
    (``type, public :: t`` — F2018 8.4.1.2 makes an ``access-spec`` there the
    entity's access attribute), and that is often the ONLY statement of it: a
    module with a bare ``private`` never lists the type in ``public ::``, so
    reading only that list hid it.  It hid more than the type — a generic
    INTERFACE may carry the type's own name (``interface t / module procedure
    construct_t``), and accessibility is by NAME (19.3.1), so a public name is
    public for the interface too.  Dropping it left the caller's
    ``t("x")`` unresolved and the lowering fell back to a structure
    constructor — which, for a type whose interface really does construct it,
    silently skipped the function (measured: gap_dg_constructor_6).

    Both spellings come from the same declaration table, so the explicit lists
    are UNIONED with the type statements' own specs rather than one replacing
    the other.
    """
    explicit_public = {n.lower() for n in getattr(mod, 'public_names', [])}
    explicit_private = {n.lower() for n in getattr(mod, 'private_names', [])}
    for stmt in getattr(mod, 'body', []) or []:
        if not getattr(stmt, 'access', ''):
            continue
        _tname = (getattr(stmt, 'name', '') or '').lower()
        if not _tname:
            continue
        if stmt.access == "public":
            explicit_public.add(_tname)
        elif stmt.access == "private":
            explicit_private.add(_tname)
    return var_visibility(
        name, False, False, bool(getattr(mod, 'private_default', False)),
        explicit_public, explicit_private) == "public"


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


def module_generic_module_procedures(mod: HirUnit) -> Dict[str, Set[str]]:
    """The specifics of *mod*'s own generics that are ITS module procedures.

    ``module procedure name`` inside an INTERFACE block names a module
    procedure of the module declaring the block (F2018 R1507); a specific
    named by an interface BODY instead is an EXTERNAL procedure the block
    merely declares, and the module owns no symbol for it.  The distinction
    is what ``module_visible_generics`` needs to record a per-specific owner.
    """
    out: Dict[str, Set[str]] = {}
    for stmt in getattr(mod, 'body', []) or []:
        if not branch_scope.is_compiled(stmt):
            continue
        if isinstance(stmt, HirInterfaceBlock) and stmt.name:
            _mp = {p.lower() for p in
                   (getattr(stmt, 'module_procedures', None)
                    or stmt.procedures)}
            out.setdefault(stmt.name.lower(), set()).update(_mp)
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
        memo: Optional[Dict[str, Tuple[Dict[str, Set[str]],
                                       Dict[str, Dict[str, str]]]]] = None,
        _visiting: Optional[Set[str]] = None,
        ) -> Tuple[Dict[str, Set[str]], Dict[str, Dict[str, str]], bool]:
    """Generic interfaces module *mname* offers, as spelling → specific names.

    Its own PUBLIC INTERFACE blocks plus everything it re-exports via USE,
    filtered by *mname*'s own USE statements and its own visibility at every
    hop (F2018 11.2.2 / 19.3.1) — the transitive walk that makes a generic
    declared behind an intermediate facade resolvable.

    Returns ``(exports, owners, cyclic)``.  *owners* answers the SECOND
    question a resolved reference needs: which module DEFINES the specific it
    selected — ``generic spelling → {specific → module}``.  An INTERFACE
    block's ``module procedure`` names must be module procedures of the
    module that declares the block (F2018 R1507), so that module is the
    owner — and it is NOT derivable from the specific's name, which two
    modules may share (``use_5`` declares ``sub`` in both ``x`` and ``y``,
    and the flat ``module_proc_map`` keeps only one of them).  The owner
    therefore travels with the generic into the caller's scope, exactly
    where the reference is resolved.

    It is per SPECIFIC, not per generic, for two reasons: one generic may be
    declared by SEVERAL blocks whose specifics live in different modules
    (gap_dg_interface_63's ``MyGet``), and a block may also list specifics
    named by an interface BODY — EXTERNAL procedures the declaring module
    owns no symbol for (gap_dg_interface_4's ``f77_blas_generic`` declares
    ``RECOPY``, which lives at top level).

    *cyclic* is ``True`` when the walk was cut by a USE cycle (invalid
    Fortran, separately reported W040): the caller must then treat the answer
    as degraded and — crucially — the result is NOT memoized, because the same
    module reached later by a NON-cyclic path would otherwise inherit the
    truncation and lose names that are genuinely visible to it.  *memo* is
    owned by the caller so a clean walk happens once per run.
    """
    if memo is None:
        memo = {}
    if mname in memo:
        return memo[mname][0], memo[mname][1], False
    mod = modules_by_name.get(mname)
    if mod is None:
        return {}, {}, False  # unknown module (native Fortran): nothing to resolve
    if _visiting is None:
        _visiting = set()
    if mname in _visiting:
        return {}, {}, True  # USE cycle → degrade, do not recurse

    result: Dict[str, Set[str]] = {}
    owners: Dict[str, Dict[str, str]] = {}
    cyclic = False
    # Own PUBLIC declarations, then the imported ones.  A generic declared by
    # SEVERAL interface blocks in one scoping unit denotes ONE generic whose
    # specific set is the UNION of every declaration (F2018 15.4.3.4.7) — a
    # local block does not hide a same-named imported one, it extends it.  A
    # module that does ``use A_mod, only: MyGet => Get`` and then writes its
    # own ``interface MyGet`` exports BOTH sets; keeping only the first
    # declaration left every caller's reference to the other module's
    # specifics unresolved (gap_dg_interface_63).
    def _add(name: str, specifics: Any, owner: str,
             own_only: Any = None) -> None:
        """Union *specifics* into *name*, recording each one's owner.

        *own_only* is the subset of *specifics* the owner is responsible for
        (a block's ``module procedure`` names); when it is given, the other
        specifics take no owner — their declaration is an interface BODY,
        i.e. an EXTERNAL procedure, and ``module_proc_owner`` must answer
        for them.
        """
        result.setdefault(name, set()).update(specifics)
        _own = owners.setdefault(name, {})
        for sp in specifics:
            if owner and (own_only is None or sp in own_only) \
                    and sp not in _own:
                _own[sp] = owner

    for name, specifics in module_generic_specifics(mod).items():
        if name_is_public(mod, name):
            _add(name, specifics, mname,
                 module_generic_module_procedures(mod).get(name))
    # Re-exports, gated on BOTH the receiving module making the name public
    # (a bare ``private`` facade re-exports nothing, F2018 8.4.1.2) and its
    # USE statement importing it.
    _visiting.add(mname)
    for stmt in getattr(mod, 'body', []) or []:
        if not (isinstance(stmt, HirUseStmt) and stmt.module_name):
            continue
        sub, sub_owners, sub_cyclic = module_visible_generics(
            stmt.module_name.lower(), modules_by_name, memo, _visiting)
        cyclic = cyclic or sub_cyclic
        for acc, specifics in sub.items():
            if not use_imports_name(stmt, acc):
                continue
            for local in use_local_names(stmt, acc):
                if name_is_public(mod, local):
                    _add(local, specifics, "")
                    # The re-exported specifics keep the owners they were
                    # reached with — the module re-exporting them owns none
                    # of them.
                    for sp, _m in (sub_owners.get(acc) or {}).items():
                        if sp in specifics:
                            owners[local].setdefault(sp, _m)
    _visiting.discard(mname)

    if not cyclic:
        memo[mname] = (result, owners)
    return result, owners, cyclic

