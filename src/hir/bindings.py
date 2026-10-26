"""GENERIC type-bound procedure dispatch — single source of truth.

A ``GENERIC :: g => s1, s2`` type-bound binding (F2018 R751) names no single
procedure: the procedure a reference ``o%g(a, b)`` calls is the specific
``s1, s2, ...`` whose dummy arguments have the TYPES of the actual arguments
(F2018 15.5.2.4).  Two layers need that answer — the type-resolution pass,
which types the reference, and the lowering, which emits the call — and they
must not answer it differently, so the rule lives here once (the
``params.py`` / ``type_identity.py`` precedent).

The same question is asked of a DEFINED OPERATOR declared as a type binding
(``generic :: operator(.in.) => s``, F2018 R450): ``a .in. b`` and
``a%in(b)`` are the same reference to the same binding, so its operands are
its actual arguments and they belong in the callee's dummy positions —
``select_type_bound_operator`` below answers that, sharing the arity/type
rule with the member-access form.

The type comparison is ``cpp_type_identity`` (``src/hir/type_identity.py``),
the same predicate the generic-interface and defined-operator matchers use.
"""

from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional

from src.hir.keyword_args import associate_actuals
from src.hir.call_args import (passed_object_dummy, without_passed_object,
                               dummy_is_unlimited_polymorphic)
from src.hir.owning import descriptor_element_type
from src.hir.type_identity import cpp_type_identity
from src.cpp_ir.cpp_types import is_scalar_descriptor_type, CppArrayType
from src.lexer.lexer import operator_name


def build_struct_bindings(ctx: Any) -> Dict[str, Dict[str, Any]]:
    """``{struct_name: {binding_name: binding}}`` for every derived type.

    A type's bindings are declared on the type definition, beside its members
    and under the same struct name, so both the resolution passes and the
    lowering read them from the same authority — ``ctx.struct_defs`` (types
    of converted modules) and ``ctx.external_struct_defs`` (types of native
    ones).  The table is built here once so no consumer folds the bindings its
    own way (``register_binding`` documents the fold).
    """
    result: Dict[str, Dict[str, Any]] = {}
    # Both tables are ANALYSIS PRODUCTS: a caller that carries only the
    # fields the type rule reads (the generic / defined-operator matchers
    # run before the passes that produce them) has no derived-type table,
    # and "no bindings" is the honest answer there rather than an
    # AttributeError that aborts the caller.
    for source in (getattr(ctx, 'struct_defs', None) or {},
                   getattr(ctx, 'external_struct_defs', None) or {}):
        for file_defs in source.values():
            for sd in file_defs:
                for b in getattr(sd, 'bindings', None) or []:
                    register_binding(result.setdefault(sd.name.lower(), {}), b)
    return result


def build_struct_proc_components(struct_defs: Any,
                                 external_struct_defs: Any = None
                                 ) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """``{struct: {member: {iface, nopass, pass_arg}}}`` for procedure-pointer
    components.

    A component declared ``PROCEDURE(iface) [, POINTER]`` (F2018 R741) holds
    a CODE ADDRESS, and the interface it names is that address's
    DECLARATION: its dummies are what a call through the component binds its
    actuals by (F2018 15.4.3.2), exactly as a ``PROCEDURE(iface) :: f``
    dummy's are.  Two readers need that fact and they run in different
    passes:

    * ``passes.call_abi_classifier``, which must give each actual its ABI
      class from those dummies — without it a ``class(t)`` dummy received the
      object's address where the callee reads the two-word descriptor
      (measured: gap_dg_proc_ptr_48's ``res = actual%boog()``);
    * ``passes.lower_to_cppir``, which needs the same interface to spell the
      call's all-``void*`` signature.

    Both read this ONE traversal of the type declarations, so the two cannot
    disagree about which interface a component is declared with.

    Read from the HIR ``HirStructureDef`` members — the declaration itself —
    never from a name-keyed side table.  A member whose ``var_type`` is not a
    ``PROCEDURE(...)`` spec contributes nothing.
    """
    out: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for source in (struct_defs or {}, external_struct_defs or {}):
        for file_defs in (source or {}).values():
            for sd in file_defs or []:
                for m in getattr(sd, 'members', None) or []:
                    vt = (getattr(m, 'var_type', '') or '').strip().upper()
                    if not vt.startswith("PROCEDURE(") or not vt.endswith(")"):
                        continue
                    out.setdefault(sd.name.lower(), {})[m.name.lower()] = {
                        "iface": vt[len("PROCEDURE("):-1].strip().lower(),
                        "nopass": bool(getattr(m, 'nopass', False)),
                        "pass_arg": (getattr(m, 'pass_arg', '') or '').lower(),
                    }
    return out


def binding_target_names(sdef: Any) -> List[str]:
    """Lowercased procedure names the bindings of derived type *sdef* reach.

    A derived type is accessible through its bindings as well as through the
    module that declares it (F2018 12.5.1 — the binding is the type's own
    access path), so any consumer that must know which procedures a type
    brings with it asks HERE rather than folding ``CppStructBinding.target`` /
    ``.generics`` its own way (AGENTS §8: one traversal per fact).  A
    non-generic binding names its procedure in ``target``; a GENERIC one names
    its specifics in ``generics``, and a specific is itself a binding of the
    same type, so both halves belong in the answer.

    Order is declaration order and duplicates are kept out, so a caller may
    feed the result straight into an ordered table.
    """
    names: List[str] = []
    for b in (getattr(sdef, 'bindings', None) or []):
        for n in ([getattr(b, 'target', '')]
                  + list(getattr(b, 'generics', None) or [])):
            n = (n or '').lower()
            if n and n not in names:
                names.append(n)
    return names


def binding_reaching(binding: Any, target: str, table: Any) -> Any:
    """The binding *target* is DECLARED under, given the one a reference named.

    ``PASS``/``NOPASS`` is a property of the BINDING DECLARATION (F2018 R447),
    and a GENERIC binding names its specifics rather than a procedure — so
    its own ``pass_arg``/``nopass`` say nothing about the specific the
    dispatch selected.  A consumer that has resolved ``target`` must therefore
    read the spec off the SPECIFIC, never off the generic it was written as:
    ``generic :: rational_t => construct_rational_t`` where the specific is
    ``nopass`` injected the object into a NOPASS call (measured:
    gap_dg_constructor_6's ``sample_rational_t % rational_t("using override")``
    emitted one actual too many, and the callee's first dummy — a
    ``CHARACTER(*)`` — received it).

    *table* is the type's own ``{binding_name: binding}`` table, the one the
    reference resolved through; the specifics are looked up there because
    that is where their declarations live.

    Falls back to *binding* itself when *target* is not a specific of it — a
    non-generic binding (whose ``target`` IS the procedure), or a dispatch
    this conversion could not resolve, where the named binding is the only
    declaration there is.
    """
    if binding is None:
        return None
    low = (target or '').lower()
    if not low:
        return binding
    if (getattr(binding, 'target', '') or '').lower() == low:
        return binding
    for g in (getattr(binding, 'generics', None) or []):
        spec = (table or {}).get((g or '').lower())
        if spec is not None \
                and (getattr(spec, 'target', '') or '').lower() == low:
            return spec
    return binding


def bound_target(binding: Any, node: Any) -> str:
    """The procedure a type-bound reference *node* calls through *binding*.

    A non-generic binding names it directly; a GENERIC one has it recorded on
    the node by ``ExprTypeResolutionPass`` (``select_generic_target`` below)
    — the same answer the pass typed the reference with.  Empty when the
    reference is not a type-bound call at all.

    A DEFERRED binding (``PROCEDURE(iface), DEFERRED``) reaches NO procedure
    of this code — the implementor is chosen at run time from the object's
    dynamic type (F2018 15.5.2.4), so there is no name to call.  The parser
    records the binding's own name in ``target`` for such a declaration
    (there is nothing else to record: the interface-name is a separate
    field), and a reader that took it for a callee emitted that name as an
    EXTERNAL procedure — ``F2C_ABI_PROC(description)``, a symbol nothing
    defines (gap_dg_typebound_proc_25/35).  The declaration is the authority
    that it names an INTERFACE, so the answer here is empty and each form's
    lowering refuses it with a diagnosis instead.
    """
    if getattr(binding, 'deferred', False):
        return ''
    return (getattr(binding, 'target', '') or
            getattr(node, 'bound_target', '') or '')


def register_binding(table: Dict[str, Any], binding: Any) -> None:
    """Record *binding* in a type's binding table *table* under its name.

    ``table`` is ``{binding_name: CppStructBinding}`` for ONE type.  A type
    has exactly one binding per name (F2018 R447/C745), but the same name can
    be declared once per conditional branch, and every branch is kept (a
    branch's declaration is a complete one for the build that takes it — the
    same reading ``step2_preproc`` documents for the emitted text).  A
    repeated name therefore ACCUMULATES its specifics rather than replacing
    the earlier declaration: that is how both reference compilers read a
    repeated ``generic :: g => ...`` (measured on gfortran and ifort), and it
    is the only reading under which each branch declaration is individually
    correct — see ``gap_duplicate_generic_binding``.

    One traversal for one fact: the type-resolution pass and the lowering both
    need this table and must not answer it differently (AGENTS §8), so they
    share this function rather than each folding the bindings their own way.
    """
    name = (getattr(binding, 'name', '') or '').lower()
    prev = table.get(name)
    if prev is None:
        table[name] = binding
        return
    merged = list(getattr(prev, 'generics', None) or [])
    for g in (getattr(binding, 'generics', None) or []):
        if g not in merged:
            merged.append(g)
    prev.generics = merged
    # A ``procedure`` binding of the same name keeps the LAST declaration's
    # target, which is what the previous last-wins fold produced; only the
    # generic list is unioned, because a repeated generic declaration is the
    # only repeated form the branch-kept sources actually produce.
    if getattr(binding, 'target', ''):
        prev.target = binding.target


def build_struct_member_types(ctx: Any) -> Dict[str, Dict[str, Any]]:
    """``{struct_name: {member_name: CppType}}`` for every derived type.

    A component's declared C++ type, read from the same two authorities
    ``build_struct_bindings`` reads (``ctx.struct_defs`` and
    ``ctx.external_struct_defs``).  Two consumers need it and may not import
    each other: ``passes.expr_type_resolution`` types member references from
    it, and ``lowering.decl_hir`` renders a declaration's extent, where a
    bound written as a component chain (``integer :: y(a%b%c)``, F2018
    8.5.8.2) needs to know whether a LINK of that chain is a scalar
    descriptor — which decides ``->`` over ``.``.

    An ``EXTENDS(parent)`` child also holds the parent COMPONENT (F2018
    7.5.1), whose Fortran name IS the parent type's name and whose field the
    emitter declares, so it is registered here as a member like any other.
    """
    from src.cpp_ir.cpp_types import CppNamedType
    result: Dict[str, Dict[str, Any]] = {}
    for source in (getattr(ctx, 'struct_defs', None) or {},
                   getattr(ctx, 'external_struct_defs', None) or {}):
        for file_defs in source.values():
            for sd in file_defs:
                declared = result.setdefault(sd.name.lower(), {})
                declared.update({m.name.lower(): m.type for m in sd.members})
    for name, parent in build_struct_extends(ctx).items():
        result.setdefault(name, {}).setdefault(parent.lower(),
                                              CppNamedType(name=parent))
    return result


def build_struct_extends(ctx: Any) -> Dict[str, str]:
    """``{struct_name: parent_struct_name}`` for every EXTENDS type.

    The parent COMPONENT of a child object (F2018 7.5.1) is declared by the
    type definition, so it is read from the same two authorities
    ``build_struct_bindings`` reads — ``ctx.struct_defs`` and
    ``ctx.external_struct_defs``.  A generic's specific is selected by the
    actuals' types, and an actual of a type that EXTENDS a dummy's type IS
    type compatible with that dummy (F2018 15.5.2.4), so the matchers need
    this chain; building it here keeps it one fold rather than one per
    consumer.
    """
    result: Dict[str, str] = {}
    for source in (getattr(ctx, 'struct_defs', None) or {},
                   getattr(ctx, 'external_struct_defs', None) or {}):
        for file_defs in source.values():
            for sd in file_defs:
                parent = getattr(sd, 'extends', '') or ''
                if parent:
                    result[sd.name.lower()] = parent.lower()
    return result


def _extends_ancestor(actual_ident: str, dummy_ident: str,
                      extends: Optional[Dict[str, str]]) -> bool:
    """Whether *actual_ident* names a type that EXTENDS *dummy_ident*.

    The chain is the type definitions' own (``build_struct_extends``), walked
    from the actual upwards.  Read only for a POLYMORPHIC dummy: a
    nonpolymorphic dummy is that exact type (F2018 15.5.2.4), so an
    extending actual is not compatible with it.
    """
    if not extends:
        return False
    cur = extends.get((actual_ident or "").lower(), '')
    seen = set()
    while cur and cur not in seen:
        if cur == (dummy_ident or "").lower():
            return True
        seen.add(cur)
        cur = extends.get(cur, '')
    return False

#: The DEFINED-I/O generic-spec spellings (F2018 R501).  The mode word is part
#: of the generic-spec, not a specific binding name — the parser records the
#: full spelling as the binding's name (``"write(formatted)"``), exactly as it
#: records ``"assignment(=)"`` for a defined assignment.
DEFINED_IO_WRITE_FORMATTED = "write(formatted)"
DEFINED_IO_READ_FORMATTED = "read(formatted)"


def defined_io_specific(struct_bindings: Dict[str, Dict[str, Any]],
                        type_name: str,
                        generic_spec: str,
                        extends: Optional[Dict[str, str]] = None
                        ) -> Optional[str]:
    """The procedure a derived type's DEFINED-I/O generic calls, or ``None``.

    F2018 12.6.4.8: a type that declares ``generic :: write(formatted) => s``
    has its I/O performed by ``s`` — the specific binding named in the
    generic-spec (R501), resolved in the SAME type's binding table (R450).

    ``None`` means the type declares no such generic, or its specific is
    DEFERRED (it names an interface, not a procedure of this code), which is
    exactly the case where no static call exists and the dynamic type would
    have to choose the procedure.  The DECLARATION is the authority: no
    consumer may guess from a name or from the presence of a procedure.
    """
    # A type INHERITS its parent's type-bound procedures (F2018 7.5.1), so a
    # generic the type does not declare itself may be its parent's — and that
    # is the ordinary case for an extending type, which usually declares no
    # defined-I/O of its own.  ``extends`` is
    # ``hir.bindings.build_struct_extends``; walking it is the same rule every
    # other binding lookup follows, not a second one.  A cycle cannot
    # terminate a lookup on a well-formed chain, and ``seen`` stops a
    # malformed one from looping.
    seen: set = set()
    _cur = (type_name or '').lower()
    table: Dict[str, Any] = {}
    while _cur and _cur not in seen:
        seen.add(_cur)
        table = (struct_bindings or {}).get(_cur) or {}
        if table.get((generic_spec or '').lower()) is not None:
            break
        _cur = (extends or {}).get(_cur, '') or ''
    generic = table.get((generic_spec or '').lower())
    if generic is None:
        return None
    for name in (getattr(generic, 'generics', None) or []):
        specific = table.get((name or '').lower())
        if specific is None or getattr(specific, 'deferred', False):
            continue
        target = getattr(specific, 'target', '') or ''
        if target:
            return target
    return None


def type_bound_binding_name(struct_bindings: Dict[str, Any],
                            generic_spec: str,
                            specific: str) -> str:
    """The BINDING NAME whose target is *specific*, under *generic_spec*.

    A GENERIC binding names no procedure of its own (F2018 R446): it lists
    the SPECIFIC bindings, and each of those names the procedure.  A
    reference ``var%<binding>(...)`` is therefore spelled with the SPECIFIC's
    name — ``generic :: assignment(=) => rma`` gives the binding ``rma``,
    whose target is ``rma``.

    *specific* is the procedure a matcher selected among those specifics
    (``select_type_bound_generic`` answers the procedure).  The binding that
    names it is read back from the same declaration, so a caller that must
    spell the REFERENCE rather than the call does not have to guess a name.

    Empty when no binding under *generic_spec* reaches *specific*, which a
    caller reads as "there is no reference to spell".
    """
    want = (specific or '').lower()
    if not want:
        return ""
    for type_table in (struct_bindings or {}).values():
        generic = type_table.get((generic_spec or '').lower())
        if generic is None:
            continue
        for name in (getattr(generic, 'generics', None) or []):
            spec_binding = type_table.get((name or '').lower())
            if spec_binding is None:
                continue
            if (getattr(spec_binding, 'target', '') or '').lower() == want:
                return (name or '').lower()
    return ""


def defined_io_binding(struct_bindings: Dict[str, Any],
                       type_name: str,
                       generic_spec: str,
                       extends: Optional[Dict[str, str]] = None
                       ) -> Optional[Any]:
    """The DEFINED-I/O generic's SPECIFIC binding, whatever its kind.

    ``defined_io_specific`` answers only the case where that binding names a
    procedure of this code, because that is the case a static call site can
    spell.  This one answers the DECLARATION: which binding the generic-spec
    names (R501, resolved in the same type's table per R450), deferred or
    not.  A caller that can resolve an implementor at RUN TIME —
    ``lowering.io_hir``'s defined-I/O statement, through the runtime's
    ``poly_binding_addr`` — reads it here for that binding's NAME and its
    INTERFACE, which together are everything such a dispatch needs
    (F2018 12.6.4.8.2 with 15.5.2.4).

    ``None`` when the type declares no such generic at all.
    """
    # Same inheritance walk as ``defined_io_specific``: an extending type
    # inherits the generic (F2018 7.5.1), so the declaring type is found by
    # following the chain, and the SPECIFIC is then read from the table the
    # generic was found in.
    seen: set = set()
    _cur = (type_name or '').lower()
    table: Dict[str, Any] = {}
    while _cur and _cur not in seen:
        seen.add(_cur)
        table = (struct_bindings or {}).get(_cur) or {}
        if table.get((generic_spec or '').lower()) is not None:
            break
        _cur = (extends or {}).get(_cur, '') or ''
    generic = table.get((generic_spec or '').lower())
    if generic is None:
        return None
    for name in (getattr(generic, 'generics', None) or []):
        specific = table.get((name or '').lower())
        if specific is not None:
            return specific
    return None


def select_generic_target(binding: Any, struct_bindings: Dict[str, Any],
                          actual_types: List[Optional[Any]],
                          callee_signatures: Dict[str, Any],
                          keyword_pairs: Any = (),
                          extends: Optional[Dict[str, str]] = None
                          ) -> Optional[str]:
    """The procedure a GENERIC binding *binding* dispatches to, or ``None``.

    ``binding`` is the generic ``CppStructBinding`` (empty ``target``,
    ``generics`` listing the specifics); ``struct_bindings`` is THAT struct's
    own binding table (``{specific_binding_name: CppStructBinding}``) — the
    same authority the generic itself was read from, so a specific is never
    looked up in a name-keyed side table.  ``actual_types`` are the CppTypes
    of the call's actual arguments, in the order the source WROTE them, and
    ``keyword_pairs`` the call's ``(dummy_name, actual_index)`` bindings —
    together the two inputs the standard's association rule consumes
    (``src/hir/keyword_args.py``): an actual written ``dummy=value`` binds to
    the dummy it NAMES (F2018 15.5.2.4), so a reference whose keyword order
    differs from the dummy order must not be compared positionally
    (``gap_type_bound_generic_keyword_order``: measured on json-fortran's
    ``call json%deserialize(str=str, p=p)`` against the specific
    ``json_parse_string(json, p, str)`` — source order matches neither
    remaining dummy, so no specific was selected and the reference stayed
    untyped -> H008).  ``callee_signatures`` is the callee authority, keyed by
    procedure name.

    This is the MEMBER-ACCESS form ``o%g(a)``: the object is the access's own
    target and is not written among the actuals, so the passed-object dummy
    is dropped from the comparison.  The defined-operator form writes its
    object as an operand and belongs in dummy position — see
    ``select_type_bound_operator``.

    ``None`` whenever the answer is not determined by the arguments — an
    unknown specific, an unmodelled actual type, an association the keywords
    do not determine, or no matching specific.  Callers must read ``None`` as
    "cannot resolve" (never as "the first specific"), so a reference this rule
    cannot place still reaches the H008 gate instead of being bound to a
    guess.
    """
    def _accepts(spec_binding: Any, sig: Dict[str, Any],
                 kw: Any, allow_extends: bool = False) -> bool:
        params = list(sig.get('params') or [])
        # The passed-object dummy is the one the binding's own pass-arg-spec
        # NAMES (F2018 R447 — the callee's first when the spec is omitted),
        # and the reference does not write it as an actual, so it is dropped
        # from the comparison; a NOPASS binding injects no object at all.
        # ``hir.call_args.passed_object_dummy`` is that authority — assuming
        # the first dummy made every ``PASS(arg)`` binding compare its actuals
        # against their PREDECESSOR's dummies and so select the wrong
        # specific (or none).
        pos = passed_object_dummy(spec_binding, params)
        if pos is None and not getattr(spec_binding, 'nopass', False):
            return False  # no passed object to strip — not a valid binding
        params = without_passed_object(params, pos)
        return _params_match(params, actual_types, kw,
                             elemental=bool(sig.get('is_elemental')),
                             extends=extends,
                             allow_extends=allow_extends)

    return _select_specific(binding, struct_bindings, callee_signatures,
                            _accepts, keyword_pairs, extends=extends)


def select_type_bound_operator(op: str,
                               operand_types: List[Optional[Any]],
                               struct_bindings: Dict[str, Dict[str, Any]],
                               callee_signatures: Dict[str, Any],
                               extends: Optional[Dict[str, str]] = None
                               ) -> Optional[str]:
    """The procedure a DEFINED OPERATOR whose operands have these types calls.

    ``op`` is the HIR operator spelling (``".in."``) and ``operand_types`` the
    CppTypes of the operands in the order the source writes them (left operand
    first).  ``struct_bindings`` is ``build_struct_bindings``'s table — every
    derived type's bindings, which is where a ``generic :: operator(X) => s``
    binding (F2018 R450) is declared — and ``callee_signatures`` the callee
    authority.

    The generic's name is the operator's own spelling
    (``src.lexer.lexer.operator_name``) and the rest of the rule — which
    operand positions are the actuals, and how a specific is picked — is
    :func:`select_type_bound_generic`'s, shared with the other generic
    bindings (a defined assignment is the same mechanism under the spec
    ``assignment(=)``).

    ``a .in. b`` and ``a%in(b)`` are the SAME reference to the same binding
    (F2018 R1031/R1033), so the operands ARE the actual arguments and Fortran's
    association rule places them POSITIONALLY: the passed object is the
    operand the source writes in the dummy the binding's pass-arg-spec names
    (R447 — the callee's first unless ``PASS(arg)`` says otherwise), and the
    reference is legal only when each operand's type is its dummy's (C456, so
    a ``PASS(me)`` binding on a SECOND dummy must be written with the object
    second).  No operand is stripped and none is moved: measured against the
    reference compiler, ``3 .op. o`` is the only legal spelling of a
    ``h(a, me)`` binding and ``o .op. 3`` is rejected, so the object's
    position in the operand list IS its dummy position.

    That makes the check the member-access form's own — the full dummy list
    against the actuals — and ``None`` when no declared type binds *op*, no
    specific takes these operands, or an operand's type cannot be named.  A
    caller must read ``None`` as "cannot resolve", never as "the first one".
    """
    spelling = operator_name(op)
    if not spelling:
        return None
    return select_type_bound_generic(spelling, operand_types, struct_bindings,
                                     callee_signatures, extends=extends)


def select_type_bound_generic(generic_name: str,
                              operand_types: List[Optional[Any]],
                              struct_bindings: Dict[str, Dict[str, Any]],
                              callee_signatures: Dict[str, Any],
                              extends: Optional[Dict[str, str]] = None
                              ) -> Optional[str]:
    """The procedure a type-bound generic *generic_name* calls for these operands.

    ``generic_name`` is the binding's own name — the generic-spec the source
    declares it under (``"subtract"`` for ``generic :: subtract => s``,
    ``"operator(.in.)"`` for a defined operator, ``"assignment(=)"`` for a
    defined assignment).  ``operand_types`` are the CppTypes of the operands
    in source order, ``struct_bindings`` is ``build_struct_bindings``'s table
    and ``callee_signatures`` the callee authority.

    ASSOCIATION: the operands are the reference's actual arguments across ALL
    the parenthesised-operator / assignment forms (F2018 R1031 ``a .op. b``,
    R1032 ``a = b``, R450's ``generic :: assignment(=) => s``), so every dummy
    is matched against its operand POSITIONALLY and nothing is stripped —
    ``PASS(me)`` names which dummy holds the passed object, and the reference
    is legal only when that operand's type is the object's (C456).  That is
    the rule :func:`select_generic_target` documents for the member-access
    form ``o%g(a)`` differing in exactly one thing: there the object is the
    access's own target and is not written among the actuals, so its dummy is
    dropped from the comparison (the member form drops it, this one does not).

    ``None`` when no declared type binds *generic_name*, no specific takes
    these operands, or an operand's type cannot be named.  A caller must read
    ``None`` as "cannot resolve", never as "the first one".
    """
    if not generic_name:
        return None

    def _accepts(_spec_binding: Any, sig: Dict[str, Any],
                 _kw: Any, allow_extends: bool = False) -> bool:
        # ELEMENTAL is the SPECIFIC's own declaration, and it is what makes an
        # ARRAY actual associate with a SCALAR dummy (F2018 15.5.2.4: "the
        # dummy argument is scalar and the actual argument is an array" is
        # legal precisely for an elemental procedure, and the association
        # compares element types).  ``_params_match`` already implements that
        # rule but only when it is told the specific is elemental; it was
        # never told, so a defined operator applied to an array operand
        # matched no specific at all and the reference fell through to the
        # INTRINSIC operator — ``x .or. y`` on a derived-type array emitted
        # ``x || y`` (measured: gap_dg_elemental_subroutine_11, and a minimal
        # probe whose SCALAR spelling of the same expression resolves
        # correctly to the binding's target).
        return _params_match(list(sig.get('params') or []), operand_types,
                             elemental=bool(sig.get('is_elemental', False)),
                             extends=extends, allow_extends=allow_extends)

    # The DECLARING type is the type of one of the operands (C456), so a
    # table an operand's type NAMES is consulted first — the same key
    # ``_member_type`` resolves ``o%s`` through: a reference resolves against
    # the type it has, never against a name.  That keeps the scan off an
    # unrelated type that merely shares a name — ``build_struct_bindings``
    # folds every type of one name under one key, so a conversion holding two
    # same-named types (one per file) would otherwise let a specific of the
    # type this reference does NOT have be picked.  Every remaining table is
    # still tried, so an object a wrapper hides (a descriptor's pointee,
    # whose identity is the wrapper's) is not lost.
    #
    # Within that, the OPERAND order decides: ``h1 + m2`` with ``h1`` of a
    # type that EXTENDS the type declaring ``operator(+)`` belongs to
    # ``h1``'s type — the specific is the one that type's own (overriding)
    # binding names, exactly as ``h1%sum(m2)`` is.  Scanning the parent's
    # table first answered ``sum_parent`` for a case whose whole point is the
    # override (gap_dg_typebound_operator_20).
    named = [cpp_type_identity(t) for t in operand_types]

    def _rank(kv: Any) -> int:
        try:
            return named.index(kv[0])
        except ValueError:
            return len(named)

    tables = list((struct_bindings or {}).items())
    for sname, table in sorted(tables, key=_rank):
        binding = table.get(generic_name)
        lookup = table
        if binding is None:
            # EXTENDS (F2018 7.5.1): the parent's bindings ARE the child's,
            # so a generic the child does not redeclare is the nearest
            # ancestor's — with the child's own table resolving the
            # specifics, because a child MAY override one and its override
            # is the specific this reference selects.
            anc = (extends or {}).get(sname, '')
            seen = {sname}
            while anc and anc not in seen:
                seen.add(anc)
                anc_table = (struct_bindings or {}).get(anc, {})
                binding = anc_table.get(generic_name)
                if binding is not None:
                    merged = dict(anc_table)
                    merged.update(table)
                    lookup = merged
                    break
                anc = (extends or {}).get(anc, '')
        if binding is None:
            continue
        target = _select_specific(binding, lookup, callee_signatures, _accepts,
                                  extends=extends)
        if target:
            return target
    return None


def _select_specific(binding: Any, struct_bindings: Dict[str, Any],
                     callee_signatures: Dict[str, Any],
                     accepts: Callable[..., bool],
                     keyword_pairs: Any = (),
                     extends: Optional[Dict[str, str]] = None
                     ) -> Optional[str]:
    """First specific of GENERIC *binding* that *accepts* (its binding, sig).

    ``accepts`` is the caller's association rule — the two reference forms
    differ in exactly that, and in nothing else: which specifics a generic
    names, which signature each has, and that the FIRST match is the only
    match (F2018 15.5.2.4 — two candidates matching would be an invalid
    program) are the same questions and are answered here once.  It is handed
    the candidate's signature and the call's keyword bindings, because both
    reference forms associate each actual with the dummy it is written at or
    NAMED — the member-access form positionally plus keywords, the
    defined-operator form by operand position (which is why it ignores them).
    """
    for _allow_extends in (False, True):
        for specific in (getattr(binding, 'generics', None) or []):
            spec_binding = (struct_bindings or {}).get(specific)
            if spec_binding is None:
                continue
            # The generic's list holds BINDING names (F2018 R751); the
            # procedure is the one that binding is bound to (its own name
            # when no ``=>`` was written).  A binding with no target is
            # itself generic — which the standard forbids as a specific —
            # so it is not a candidate.
            target = getattr(spec_binding, 'target', '') or ''
            if not target:
                continue
            sig = (callee_signatures or {}).get(target)
            if sig is None:
                continue
            if accepts(spec_binding, sig, keyword_pairs,
                       _allow_extends):
                return target
    return None


def _params_match(params: List[Any],
                  actual_types: List[Optional[Any]],
                  keyword_pairs: Any = (),
                  elemental: bool = False,
                  extends: Optional[Dict[str, str]] = None,
                  allow_extends: bool = False) -> bool:
    """Whether *params* accept the actuals they are ASSOCIATED with.

    Fortran's association rule (F2018 15.5.2.4): each actual binds to the
    dummy it is written at, or the one it NAMES when written ``dummy=value``
    — never to whatever dummy happens to sit at the same position in source
    order.  ``src/hir/keyword_args.py`` is that rule; this function asks it
    which actual each dummy receives and then checks the two conditions the
    standard puts on the association: a dummy with no actual must be
    OPTIONAL, and every associated pair must have the same type.  A ``None``
    type identity on either side cannot be proven equal — the identity
    predicate is the authority and it never guesses.

    ``keyword_pairs`` is the call's ``(dummy_name, actual_index)`` binding.
    The names are used as written, against *this* candidate's dummy list:
    that is what the association rule reads, and it is the right question
    because a keyword actual of a reference names the dummy of the SPECIFIC
    the reference selects (F2018 12.5.2.4 — an interface block declares no
    dummies of its own).  A name no dummy of this candidate has leaves the
    association undeterminable, so the candidate is refused rather than
    guessed at positionally.  One rule, both reference forms: this is the
    same call ``GenericInterfaceResolvePass`` makes of it for an ordinary
    (non-type-bound) generic reference.
    """
    slots = associate_actuals(len(actual_types), keyword_pairs,
                              [getattr(p, 'name', '') for p in params])
    if slots is None:
        return False
    for hp, slot in zip(params, slots):
        if slot is None:
            if not getattr(hp, 'is_optional', False):
                return False
            continue
        dummy_ident = _ident(getattr(hp, 'cpp_type', None))
        if dummy_is_unlimited_polymorphic(hp):
            # ``CLASS(*)`` declares NO type, so it is compatible with an
            # actual of any type (F2018 15.5.2.4 p1) and there is nothing to
            # compare.  Its identity is the descriptor's own name, which no
            # actual ever equals — so without this a defined assignment (or
            # generic) whose dummy is unlimited polymorphic selected no
            # specific at all and the reference stayed intrinsic
            # (gap_dg_pr114012's ``i = 1`` on ``type(custom_int)``).
            continue
        if dummy_ident is None:
            return False
        actual_ident = _ident(actual_types[slot])
        if elemental and actual_ident is not None:
            # ELEMENTAL (F2018 15.5.2.4): an array actual IS associated with
            # the procedure's scalar dummy — the element type is what the
            # association compares, so the rank is stripped from the ACTUAL
            # before the identity test (never from the dummy: a genuine rank
            # mismatch there is still a different specific).
            _at = actual_types[slot]
            if isinstance(_at, CppArrayType):
                actual_ident = _ident(_at.element_type)
        if dummy_ident != actual_ident:
            # A POLYMORPHIC dummy is type compatible with an actual whose
            # type EXTENDS it (F2018 15.5.2.4: the declared types must be
            # the same, or the dummy's must be an extension of the actual's
            # — here the reverse holds, the ACTUAL is the extension).  Read
            # from the type definitions' own EXTENDS chain; a nonpolymorphic
            # dummy stands for exactly one type and accepts no extension.
            if not (allow_extends
                    and getattr(hp, 'is_polymorphic', False)
                    and actual_ident is not None
                    and _extends_ancestor(actual_ident, dummy_ident, extends)):
                return False
    return True


def _ident(cpp_type: Optional[Any]) -> Optional[str]:
    """Type identity of a DUMMY or ACTUAL in this comparison.

    ``cpp_type_identity`` on the POINTEE of a scalar descriptor: the
    POINTER / ALLOCATABLE attribute is not part of the type a specific is
    distinguished by (F2018 15.5.2.4 excludes exactly those attributes), and
    the two sides of an association do not record it in the same place — a
    ``type(t), pointer`` DUMMY carries the plain type while the same
    declaration as an ACTUAL resolves to the ``f2c::scalar_ptr<t>``
    descriptor it is passed as.  Comparing the descriptors' rendered template
    names would make every such pair "different types" (json-fortran's
    ``call me%core%get(me%p, path, val, ...)``); comparing the pointee is what
    the rule asks for.
    """
    if is_scalar_descriptor_type(cpp_type):
        cpp_type = descriptor_element_type(cpp_type)
    return cpp_type_identity(cpp_type)
