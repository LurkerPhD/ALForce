"""Which struct a Fortran type spelling denotes in a scoping unit.

One question, asked from three layers: ``TypeDeclPass`` (how a declaration's
type is mapped and how the structs themselves are emitted), ``DeclResolutionPass``
(a symbol that was typed before any rename map existed), and
``ExprTypeResolutionPass`` (a structure constructor's value).  It lives in
``src/hir/`` because those consumers sit in layers that may not import each
other, and because three hand-written copies of the same composition is how
they drift apart — the same reasoning that put the unit-parameter authority in
``hir.params`` and the owner lookup in ``hir.proc_owner``.

Three facts compose, in this order:

1. **USE rename** (F2018 11.2.2).  ``use m, Alias => Original`` makes
   ``Alias`` another spelling of the SAME entity, and a struct is emitted
   under the DECLARING spelling.  Authority: ``ctx.module_rename_map``,
   keyed by the scope key of the unit that spells the USE.

2. **The owning module's emitted spelling** (F2018 19.1).  A derived type's
   scope is its scoping unit, so two modules may declare the same spelling
   and mean two different types; C++ has one global struct namespace, so all
   but the surviving definition are emitted under a unit-derived name.
   ``ctx.module_rename_owner`` answers WHICH module an ``(alias, declared)``
   pair was imported from — that module's own entry of
   ``ctx.local_type_renames`` is its emitted spelling, and it is NOT this
   unit's entry: reading the alias against the local map alone answered the
   survivor's spelling for both aliases of one spelling (measured:
   gap_dg_host_assoc_types_2, where ``overloaded_type_s => overloaded_type``
   and ``overloaded_type_d => overloaded_type`` both resolved to the
   single-precision struct, so a generic dispatch on the double-precision
   value bound the single-precision specific).

3. **This unit's own collision** (F2018 19.1 again, for a name declared
   HERE).  Authority: ``ctx.local_type_renames`` at this unit's key, which
   also carries the host-association propagation TypeDeclPass performs.

Empty maps everywhere is the ordinary case — a file that declares each type
spelling once, or uses none — and answers the identity, so a unit outside
``run`` (or a duck-typed lowering context) is never a special case.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple

ScopeKey = Tuple[str, str]


def module_scope_keys(hir_units: Any) -> Dict[str, ScopeKey]:
    """``{module name: its scope key}`` for the MODULE units of a conversion.

    The bridge from ``ctx.module_rename_owner``'s module NAME to the key
    ``ctx.local_type_renames`` is stored under.  Only MODULE units are
    indexed: a USE statement can only name a module (a SUBMODULE's kind is
    deliberately distinct for this reason — F2018 R1416, no USE may name it).
    """
    out: Dict[str, ScopeKey] = {}
    for hu in hir_units or []:
        if getattr(hu, 'kind', None) is None or not getattr(hu, 'name', ''):
            continue
        # Compare by the enum's own identity rather than importing it: this
        # module is imported by ``src/passes`` and by lowering, and a duck-
        # typed unit in a unit test carries whatever the test built.
        if getattr(hu.kind, 'name', '') != 'MODULE':
            continue
        out[(hu.name or '').lower()] = (hu.file_id, (hu.name or '').lower())
    return out


def rename_table(ctx: Any, key: ScopeKey) -> Dict[str, str]:
    """``{type identifier: struct name emitted}`` in the unit at *key*.

    Both directions of the composition are expressed here, in the one order
    they hold: an alias resolves to its declaring spelling, that spelling
    resolves to the emitted name in the module it came from, and a name this
    unit declares resolves to its own emitted name.

    The KEY SPACE of the answer is the emitted C++ IDENTIFIER
    (``abi.mangle.derived_type_name``), not the source spelling, because the
    collision half of the composition has no other space to live in: a
    structure definition reaches the HIR already mangled (``ast_to_hir``
    stores ``derived_type_name(...)`` as ``HirStructureDef.name``), so
    ``local_type_renames`` is keyed by the identifier and the source spelling
    is not recoverable from it.  The USE half is keyed by the spelling the
    source wrote, so it is converted here — otherwise the two halves are
    joined across a mismatch and a lookup answers the identity for exactly
    the names that needed escaping.

    Measured: ``gap_dg_alloc_comp_bounds_1`` declares ``type struct``
    (``struct_`` after the C++-keyword escape) in two internal procedures.
    The non-survivor's struct was emitted as ``struct__foo`` and its
    declaration took that name, but its structure constructor still named
    ``struct_`` — the survivor's type — so the constructor's component
    ``assign_component`` was instantiated with the wrong struct (CPP_BUILD_FAIL).
    """
    from src.abi.mangle import derived_type_name
    use = (getattr(ctx, 'module_rename_map', None) or {}).get(key) or {}
    local = (getattr(ctx, 'local_type_renames', None) or {}).get(key) or {}
    if not use:
        return local
    owners = getattr(ctx, 'module_rename_owner', None) or {}
    keys = getattr(ctx, 'module_scope_keys', None)
    if keys is None:
        keys = module_scope_keys(getattr(ctx, 'hir_units', None))
    local_all = getattr(ctx, 'local_type_renames', None) or {}
    out: Dict[str, str] = {}
    for alias, declared in use.items():
        owner = owners.get((alias, declared))
        owner_key = keys.get(owner) if owner else None
        owner_map = (local_all.get(owner_key) or {}) if owner_key else {}
        # The DECLARED spelling is what the local maps key, and they key it
        # as the emitted identifier — the same translation the alias gets.
        _decl = derived_type_name(declared)
        out[derived_type_name(alias)] = (owner_map.get(_decl)
                                         or local.get(_decl, _decl))
    out.update(local)
    return out
