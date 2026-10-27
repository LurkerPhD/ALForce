"""Which module a procedure NAME belongs to — the one owner lookup.

A call (or a procedure designator) written ``name`` reaches the code address
at ONE symbol, and which symbol that is depends on the module the procedure
lives in: a module-contained procedure is reached at its module-mangled
symbol (``F2C_ABI_MODULE(mod, name)``), a top-level external at the bare
``F2C_ABI_PROC(name)``.  ``module_proc_owner`` answers that question.

It lives in ``src/hir/`` because its consumers sit in different layers that
may not import each other: ``src/lowering/`` (every call, procedure actual,
and procedure-pointer component's default initializer) and
``src/passes/type_decl_pass.py`` (which maps a derived type's components and
must spell the same address).  Re-deriving the answer in a pass — or in a
second helper — is how the two would drift; the same reasoning that put the
unit-PARAMETER authority in ``src/hir/params.py`` and the scalar
owning-descriptor predicate in ``src/hir/owning.py``.

``ctx`` is duck-typed on the fields the lookup reads (``global_symbols``,
``module_rename_owner``, ``module_rename_map``, ``module_proc_members``,
``module_proc_map``, ``module_proc_imports``, ``file_id``, ``unit_name``,
``parent_unit_name``): ``lowering.expr_hir.LowerContext`` satisfies it, and so
does a view built from a pass context (``TypeDeclPass._proc_init_resolver``).
"""

from __future__ import annotations

from typing import Any


def module_proc_owner(name: str, ctx: Any, declaring_module: str = "") -> str:
    """The module whose mangled symbol a call to *name* must reach.

    ``name`` is the LOCAL spelling as it appears in the source.  Its owning
    module is:

    0. the module that DECLARES the type a type-bound binding was found on,
       when *name* is a procedure of that module.  ``procedure-name`` in a
       type-bound-proc-decl is the name of an accessible module procedure
       (F2018 C774), and the module meant is the one containing the type —
       so it outranks every name-keyed answer below (``use_24``: ``mod1``
       and ``mod2`` both define ``my_get`` and the flat map holds only one).
       A target that is NOT a member of that module is an external procedure
       with an explicit interface (the other half of C774), which the caller
       owns no symbol for — so the rule then falls through.
    1. the module the name was IMPORTED FROM, when ``name`` is a USE-rename
       alias.  This is the only answer that is correct when two modules export
       the same original name: ``module_proc_map`` keys on the ORIGINAL name
       and holds just one of them, so a caller doing
       ``use a_m, only: shared_a => shared`` / ``use b_m, only: shared_b =>
       shared`` would otherwise have both calls mangled with whichever module
       won — and which one won varied with PYTHONHASHSEED (round-20 audit,
       group C finding 3);
    2. otherwise, ``module_proc_map``'s owner for the name, i.e. the previous
       behaviour for every call that does not go through an alias.

    Returns "" when the name is not a module procedure (a top-level external
    procedure keeps the bare F2C_ABI_PROC spelling).
    """
    if not name:
        return ""
    # An explicit EXTERNAL declaration in the CALLING unit outranks the map.
    # ``module_proc_map`` is keyed by procedure name alone, so it is global:
    # a module procedure claims its name everywhere, and a caller that
    # declares the same name EXTERNAL means the TOP-LEVEL procedure.  LAPACK
    # has both — ``sisnan`` is a public module procedure of ``la_xisnan``
    # (SRC/la_xisnan.F90) AND a standalone ``SRC/sisnan.f`` — and sgebal.f
    # says ``EXTERNAL SISNAN``, so mangling it to ``__la_xisnan_MOD_sisnan``
    # referenced a symbol that module never defines
    # (``'__la_xisnan_MOD_sisnan' was not declared in this scope``).
    # The dependency direction is not derivable from the callee, so the
    # caller's own declaration is the authority (same shape as the R12 fix).
    _caller = ctx.global_symbols.lookup_current(name.lower())
    if _caller is not None and getattr(_caller, 'is_external', False):
        return ""
    # A LOCAL DATA declaration of the name outranks the map for the same
    # reason an EXTERNAL one does, and by the same rule (F2018 15.4.3: a
    # declaration in the unit's own scoping unit shadows every use- and
    # host-associated entity of that name).  ``integer :: setbd`` inside a
    # module's subroutine declares ``setbd`` there as an INTEGER — the
    # declaration doubles as the (implicitly external) function's type — so
    # the call reaches the top-level ``setbd``, not the module's ENTRY point
    # of the same spelling.  A name the unit merely IMPORTED is not a local
    # declaration: ModuleUsePass installs the module's OWN symbol, which for a
    # module procedure carries ``is_procedure``, and an array actual never
    # reaches here (the array-as-call arm claims it first).  So "a unit-scope
    # symbol that is none of those" is exactly a local data declaration.
    # Measured: gap_dg_contained_3 — nxtstg2's ``i = setbd()`` answered the
    # module's 99 instead of the external 42.
    #
    # ``declares_data`` and not merely "an entry exists": the annotator mints
    # a TYPELESS placeholder for a call-shaped name, so a USE-imported module
    # procedure this unit's host association reaches (``callee``) looked
    # exactly like a local INTEGER declaration and was answered as an
    # external — the call was emitted at ``F2C_ABI_PROC(callee)``, a symbol
    # nothing defines (measured: gap_char_dummy_shadow_module_array).  A
    # genuine local declaration carries a type; a placeholder carries none.
    if _caller is not None and _caller.declares_data and not (
            getattr(_caller, 'is_procedure', False)
            or getattr(_caller, 'is_array', False)
            or getattr(_caller, 'is_dummy', False)
            or getattr(_caller, 'is_stmt_func', False)
            or getattr(_caller, 'is_proc_pointer', False)
            or getattr(_caller, 'is_parameter', False)
            or getattr(_caller, 'is_bind_c', False)):
        return ""
    if declaring_module:
        _decl = declaring_module.lower()
        _decl_members = ctx.module_proc_members.get(_decl)
        if _decl_members and name.lower() in _decl_members:
            return _decl
    # A unit-local TYPE declaration of the name HIDES any host-associated
    # module procedure of that name (F2018 19.3.1: a name declared in a
    # scoping unit is local to it), and a name so declared that is then
    # called denotes an EXTERNAL procedure of the declared type — the rule
    # gfortran implements for PR33897 (gap_dg_contained_3: ``integer ::
    # setbd`` inside a module procedure made the call external instead of
    # re-entering the module's own ENTRY).  The caller's own scope is the
    # authority.  Excluded: a dummy (a procedure argument), a program unit
    # (its own declaration), a statement function (its own definition), and
    # the unit's OWN name / ENTRY name / RESULT variable (a recursive call
    # names a procedure, not this local).
    if (_caller is not None
            and _caller.declares_data
            and getattr(_caller, 'used_as_function', False)
            and not (_caller.is_dummy or _caller.is_procedure
                     or _caller.is_stmt_func)
            and name.lower() != (ctx.unit_name or "").lower()
            and name.lower() not in (getattr(ctx, 'entry_names', None) or ())
            and name.lower() != (getattr(ctx, 'result_name', '') or '')):
        return ""
    if ctx.module_rename_owner:
        orig = resolve_rename(name, ctx)
        owner = ctx.module_rename_owner.get((name, orig))
        if owner:
            return owner
    # 2a. The module this unit's own USE association imported the name FROM.
    # That is what Fortran name resolution binds (F2018 11.2.2), and it is
    # the only answer that survives two modules exporting one name: the flat
    # map below keeps ONE owner per bare name, so every caller of ``func``
    # reached the same module even though each unit had ``use``d its own
    # (gap_dg_entry_14).  ``module_proc_imports`` holds one owner per
    # spelling by construction; an ambiguous import is absent from it.
    #
    # USE association outranks HOST association, so this is asked BEFORE the
    # own-module membership below (F2018 19.3.1: the host scoping unit is
    # consulted only when the reference is not otherwise resolved — "if (1),
    # (2) and (3) do not apply, if the scoping unit has a host scoping unit").
    # A module procedure calls ``fun`` with ``use m`` in scope while its OWN
    # module ``m2`` also contains a ``fun``: the used one is meant, and
    # answering with the host's called the wrong body — the exact defect
    # gap_dg_use_13 is a regression test for (PR44360, "the used subroutine
    # was not the use-associated but the host associated one"; its reference
    # run reaches no STOP).
    _imports = (getattr(ctx, 'module_proc_imports', None) or {}).get(
        (ctx.file_id, (ctx.unit_name or "").lower()))
    if _imports:
        _owner = _imports.get(name.lower())
        if _owner:
            return _owner
    # 2b. The name is a procedure of the CALLING unit's OWN module.  The flat
    # ``module_proc_map`` below holds ONE owner per bare name, so when two
    # modules each declare a procedure of the same name it answers with
    # whichever was built last — and a call written inside the other module
    # (a CONTAINS procedure naming its own module's sibling, or such a
    # procedure passed as an actual) then referenced the wrong module's
    # symbol.  016-json-fortran's jf_test_44/45 each pass their own
    # ``callback`` to ``json_get_array``; one module's symbol was used for
    # both.  The per-module membership is the authority the flat map cannot
    # represent.  ``parent_unit_name`` is the containing module for a CONTAINS
    # procedure (the unit whose body is being lowered).
    #
    # Reached only when this unit did not USE-import the name, which is when
    # host association is what the source means.
    _own_mod = (ctx.parent_unit_name or ctx.unit_name or "").lower()
    if _own_mod:
        _members = ctx.module_proc_members.get(_own_mod)
        if _members and name.lower() in _members:
            return _own_mod
    return ctx.module_proc_map.get(resolve_rename(name, ctx), "")


def resolve_rename(name: str, ctx: Any) -> str:
    """Resolve a USE-rename alias to its original module name.

    When a program does ``use mod, only: new => old``, the local name
    ``new`` is an alias for ``old``.  This function looks up ``name``
    in the current unit's rename map and returns the original name
    if found, or the original ``name`` unchanged.
    """
    if name and ctx.module_rename_map:
        rkey = (ctx.file_id, ctx.unit_name)
        unit_renames = ctx.module_rename_map.get(rkey, {})
        if name in unit_renames:
            return unit_renames[name]
    return name
