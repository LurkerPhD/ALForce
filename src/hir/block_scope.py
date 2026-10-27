"""BLOCK-construct scoping: give a construct's local entities their own names.

F2018 8.1.4 makes a ``BLOCK`` construct a SCOPING UNIT (19.1: "the scoping
unit ... is the block construct"), so two constructs in one program unit may
declare the same spelling and mean two DIFFERENT entities.  Every name inside
a construct resolves first to that construct's own declaration and only
outward when it declares none (19.3.1's host association, one level in).

This build FLATTENS a construct into its host's statement list rather than
emitting a C++ scope (the bridge states the expansion at its single point,
``ast_to_hir._convert_body``).  Flattening is what loses the rule: with both
declarations at the host's level, the symbol table keeps ONE entry per
spelling — whichever the collector saw last — and every reference in both
constructs then reads that one entity.  Measured consequences:

* ``gap_dg_associate_49`` — four constructs each declare ``integer a`` with a
  different KIND; the survivor's kind answered ``kind(a)`` in all four, so
  ``integer(kind(z)) :: a`` (kind 8) reported 4;
* ``gap_dg_defined_assignment_9`` — one construct's scalar ALLOCATABLE
  ``type(parent) :: left`` and another's ``type(parent), allocatable ::
  left(:)`` merged, so the scalar one became an array and
  ``if (left%foo%i /= 20)`` tested an array of LOGICAL.

The answer is a per-construct RENAME, in the same shape the bridge already
uses for two other synthetic scopes (``_f2c_assoc_<name>_<n>`` for an
ASSOCIATE selector, ``_f2c_selsel_<name>_<n>`` for a SELECT TYPE associate
name).  The spelling starts with ``_``, which no Fortran name can, so a
generated name can never collide with a source spelling.

Renaming is the DECLARATION plus every REFERENCE the construct makes to it —
and only those: a spelling the construct does not declare belongs to an outer
scope and keeps its name.  Nested constructs need no coordination here
because ``_convert_body`` recurses innermost-first: an inner construct's
declaration has already been renamed when the outer walk runs, so the outer
map (keyed on the source spelling) can no longer match it.  That ordering is
exactly the standard's shadowing rule, obtained by construction rather than
by a second visibility test.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List

from src.hir.nodes import (
    HirAllocate, HirAllocation, HirArrayRef, HirBlockEnd, HirCrayPointerPair,
    HirDataPair, HirDeclaration, HirDeallocate, HirDoLoop, HirForallIndex,
    HirImpliedDo, HirPointerAssignment, HirSubstringRef, HirVariable,
)

#: Node classes whose ``name`` denotes a VARIABLE designator's base.  A
#: procedure name (``HirCall.name`` / ``HirFunctionCall.name``) is NOT one:
#: a construct cannot declare a procedure, so renaming there would invent a
#: name no declaration introduces.
_DESIGNATOR_NODES = (HirVariable, HirArrayRef, HirSubstringRef)

#: Statements that name a variable in a plain STRING field instead of a
#: designator node — the ALLOCATE/DEALLOCATE target, the STAT= variable, a
#: DO's loop variable, a pointer association's pointer, a Cray pointer pair.
#: Each is a reference the construct makes, so a flattened construct renames
#: it exactly like a designator.  Omitting them is not benign: the two halves
#: of one statement then spell DIFFERENT entities, which is what produced a
#: stray ``w.resize()`` beside a correctly renamed ``&_f2c_blk3_w``
#: (gap_dg_select_rank_1) — and an unrenamed reference in a construct that
#: declares the name is not a host reference, it is a second, implicit one.
#: ``HirAllocation.target`` / ``HirDeallocate.targets`` are designator nodes
#: and need no entry here; the string forms are the fallback lowering uses
#: when no target expression was built.
#: Statements that name a variable through a NESTED node's string field —
#: ``DATA`` is the one construct whose targets are plain text rather than
#: designator nodes: each ``HirDataPair`` carries ``target`` as a string (a
#: structure component gets its own designator, handled above).  A BLOCK that
#: declares ``type(t) :: x`` and then writes ``data x /t()/`` renamed the
#: DECLARATION and left the DATA target at the source spelling, so the
#: initializer lowered against an entirely different symbol — one the implicit
#: rule typed as REAL, emitting ``static f2c_r4 x = t{};`` beside the correct
#: ``t _f2c_blk1_x;`` (measured: gap_dg_pr67616).  ``_walk`` reaches the pairs
#: through the dataclass-field walk below, so naming the pair class here is
#: the whole fix.
_STRING_REF_FIELDS = {
    HirAllocation: ('name',),
    HirAllocate: ('stat_var',),
    HirDeallocate: ('names', 'stat_var'),
    HirDoLoop: ('var_name',),
    HirPointerAssignment: ('pointer_name',),
    HirCrayPointerPair: ('pointer_name', 'pointee_name'),
    HirForallIndex: ('var',),
    HirDataPair: ('target',),
}


def block_local_name(name: str, counter: int) -> str:
    """The emitted name for a BLOCK-scoped entity.

    ``_`` cannot start a Fortran identifier, so no source spelling collides
    with the result — the same guarantee ``_f2c_assoc_*`` relies on.
    """
    return f"_f2c_blk{counter}_{name}"


def rename_block_locals(stmts: List[Any], decls: Iterable[Any],
                        counter: int) -> Dict[str, str]:
    """Rename the entities *decls* declares, and every reference in *stmts*.

    *decls* is the construct's own declaration-entity list (the same objects
    the statements hold, since the bridge collects them from the statements
    it built).  *stmts* is the construct's converted body, AFTER any nested
    construct inside it has already renamed its own entities.

    Returns ``{source spelling: emitted name}`` — the map is the record of
    what was renamed, for a caller that has to say so in a diagnostic.
    """
    symbols = [s for s in decls if (getattr(s, 'name', '') or '')]
    mapping: Dict[str, str] = {}
    for sym in symbols:
        low = sym.name.lower()
        if low and low not in mapping:
            mapping[low] = block_local_name(sym.name, counter)
    if not mapping:
        return {}
    for sym in symbols:
        new = mapping.get(sym.name.lower())
        if new is None:
            continue
        _rename_symbol(sym, new)
    for stmt in stmts:
        _walk(stmt, mapping, set())
    return mapping


def _rename_symbol(sym: Any, new: str) -> None:
    """Move *sym* to *new*, carrying an explicitly identical ``cpp_name``.

    ``cpp_name`` is the emitted spelling when a producer set it; an empty one
    is filled in from ``name`` by SymbolCollectorPass, so only a value that
    merely echoed the OLD name has to travel with it.
    """
    old = (getattr(sym, 'name', '') or '')
    sym.name = new
    cpp = (getattr(sym, 'cpp_name', '') or '')
    if cpp and cpp.lower() == old.lower():
        sym.cpp_name = new


def _walk(node: Any, mapping: Dict[str, str], seen: set) -> None:
    """Rewrite designator bases in *node* and everything under it, in place."""
    if node is None:
        return
    if isinstance(node, (list, tuple)):
        for item in node:
            _walk(item, mapping, seen)
        return
    if isinstance(node, dict):
        for item in node.values():
            _walk(item, mapping, seen)
        return
    if isinstance(node, HirImpliedDo):
        # An implied-DO's loop variable has the SCOPE of its own implied-DO,
        # but F2018 19.4 gives it "the type and type parameters that it would
        # have if it were the name of a variable in the scoping unit that
        # includes the array constructor" — so a BLOCK that declares the name
        # states the type.  The variable is renamed WITH its body for that
        # reason: the enclosing declaration is the type authority, and the
        # two readers that need it (the constructor's element type, and
        # ``_implied_do_var_type``) both resolve the spelling through the
        # symbol table.  Renaming only one of the two produced a mismatch:
        # the parameter kept the raw spelling (typed by the file-scope
        # IMPLICIT default) while the body read the block's variable, so
        # ``allocate(v, source=reshape([(i, i=1,8)], [2,2,2]))`` inside
        # ``integer(4) :: i`` built an ``f2c_i8`` array of ZEROS
        # (measured: gap_dg_select_rank_1's block ``unlimited``, whose
        # sum must be 36).
        new_var = mapping.get((node.var or '').lower())
        if new_var is not None:
            node.var = new_var
        for e in node.body or []:
            _walk(e, mapping, seen)
        for e in (node.start, node.end, node.step):
            _walk(e, mapping, seen)
        return
    if isinstance(node, _DESIGNATOR_NODES):
        new = mapping.get((node.name or '').lower())
        if new is not None:
            node.name = new
        # Fall through: a substring's ``target``/``indices`` and an array
        # ref's subscripts are themselves references.
    elif isinstance(node, HirDeclaration):
        for sym in node.variables or []:
            new = mapping.get((sym.name or '').lower())
            if new is not None:
                _rename_symbol(sym, new)
    elif isinstance(node, HirBlockEnd):
        for sym in node.variables or []:
            new = mapping.get((sym.name or '').lower())
            if new is not None:
                _rename_symbol(sym, new)
    else:
        for cls, fnames in _STRING_REF_FIELDS.items():
            if not isinstance(node, cls):
                continue
            for fname in fnames:
                val = getattr(node, fname, None)
                if isinstance(val, str):
                    new = mapping.get(val.lower())
                    if new is not None:
                        setattr(node, fname, new)
                elif isinstance(val, list):
                    for i, item in enumerate(val):
                        if isinstance(item, str):
                            new = mapping.get(item.lower())
                            if new is not None:
                                val[i] = new
    if id(node) in seen:
        return
    seen.add(id(node))
    # Walk EVERY dataclass field, whatever the node's class: an argument
    # wrapper (``HirCallArg``), a construct's body list and an expression's
    # operands all carry references, and only asking the classes that happen
    # to be ``HirStmt``/``HirExpr`` left ``kind(a)``'s operand unrenamed —
    # measured on gap_dg_associate_49, where the renamed declaration stood
    # beside a reference still spelling the old name (which the implicit
    # rule then typed ``f2c_r4`` into a SECOND, stray declaration).
    fields = getattr(node, '__dataclass_fields__', None)
    if not fields:
        return
    for fname in fields:
        _walk(getattr(node, fname, None), mapping, seen)
