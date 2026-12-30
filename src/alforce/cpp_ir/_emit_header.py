"""Header, struct, common-block, and module-namespace emission helpers for CppEmitter."""

from __future__ import annotations
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from alforce.cpp_ir.cpp_types import (
    CppType, CppArrayType,
    CppFundamentalType,
    CppNamedType,
    CppPointerType,
    CppTemplateType, KIND_CLASS_DESC, KIND_POLY, KIND_SCALAR_PTR,
    CppStringType, CppReferenceType,
)
from alforce.cpp_ir.nodes import (
    CppTranslationUnit,
    CppStructBinding,
    CppStructDef,
    CppStructMember,
    CppFunction,
    CppGlobalVar,
    CppCommonBlock,
)
from alforce.cpp_ir.expressions import (
    CppAddrOf,
    CppExpression,
    CppInitializerList,
    CppReinterpretCast,
    CppVariableRef,
)
from alforce.abi.names import (
    POLY_OPT_OUT_MACRO,
    common_scalar_layout,
    module_namespace_name,
)
from alforce.abi.mangle import safe_ident
from alforce.abi.target import DEFAULT_TARGET


from alforce.cpp_ir._emit_base import (
    _is_scalar_fill_init,
    emit_type,
    module_array_is_farrs,
)
from alforce.cpp_ir._emit_stmts import _emit_function

def emit_header(tu: CppTranslationUnit) -> str:
    """Emit the ``.h`` file."""
    lines: List[str] = []
    guard = _emit_header_guard(tu, lines)
    # Struct forward declarations first: the extern "C" block below NAMES
    # derived-type structs (a function returning ``json_core``), and C++ lets
    # a declaration use an incomplete return type — so the names must be
    # visible before it, while the complete definitions come after.
    #
    # That order is what lets a struct member's DEFAULT INITIALIZER name a
    # procedure (``void* p = reinterpret_cast<void*>(&F2C_ABI_MODULE(..))``):
    # the initializer is part of the struct definition, so the procedure must
    # be declared before it — a name declared later in the file is not
    # visible there.  Emitting the definitions after the declarations is
    # therefore required, not cosmetic.
    if tu.forward_decls and tu.struct_defs:
        for sd in tu.struct_defs:
            _alias_attr = "F2C_MAY_ALIAS " if sd.is_sequence else ""
            lines.append(f"struct {_alias_attr}{sd.name};")
        lines.append("")
    # Forward declarations (wrapped in extern "C" for ABI linkage)
    if tu.forward_decls:
        lines.append('extern "C" {')
        for fd in tu.forward_decls:
            if fd.lstrip().startswith('#'):
                lines.append(fd)
                continue
            fds = fd if fd.endswith(';') else fd + ';'
            lines.append(f"    {fds}")
        lines.append("} // extern \"C\"")
        lines.append("")
    struct_names = {sd.name for sd in tu.struct_defs}

    def _type_names_struct(tp: Optional[CppType]) -> bool:
        if tp is None or not struct_names:
            return False
        if isinstance(tp, CppNamedType):
            return tp.name in struct_names
        if isinstance(tp, (CppPointerType, CppReferenceType)):
            return _type_names_struct(tp.pointee_type)
        if isinstance(tp, CppArrayType):
            return _type_names_struct(tp.element_type)
        if isinstance(tp, CppTemplateType):
            import re

            return _type_names_struct(tp.element_type) or any(
                re.search(rf"\b{re.escape(sn)}\b", tp.name) is not None
                for sn in struct_names
            )
        return False

    has_preproc_gvs = any(gv.preproc_directive for gv in tu.global_vars)
    pre_struct_gvs: list[CppGlobalVar] = []
    post_struct_gvs: list[CppGlobalVar] = list(tu.global_vars)
    if tu.struct_defs and tu.global_vars and not has_preproc_gvs:
        pre_struct_gvs = [gv for gv in tu.global_vars if not _type_names_struct(gv.type)]
        post_struct_gvs = [gv for gv in tu.global_vars if _type_names_struct(gv.type)]

    if pre_struct_gvs:
        _emit_header_global_vars(tu, lines, global_vars=pre_struct_gvs)
    _emit_struct_defs(tu, lines)
    # Global vars (in header, as extern)
    if post_struct_gvs:
        _emit_header_global_vars(tu, lines, global_vars=post_struct_gvs)
    _emit_header_module_namespaces(tu, lines)
    lines.append(f"#endif // {guard}")
    return "\n".join(lines)


def _header_guard_name(tu: CppTranslationUnit) -> str:
    """The include-guard identifier for this header (also a unique suffix)."""
    guard_src = tu.header_guard_path or tu.header_name
    guard = re.sub(r"[^A-Za-z0-9_]", "_", guard_src.upper()) \
        if guard_src else "HEADER_H"
    if guard and guard[0].isdigit():
        guard = "F2C_" + guard
    return guard


def _emit_header_guard(tu: CppTranslationUnit, lines: List[str]) -> str:
    """Emit the include guard and runtime includes; returns the guard name."""
    guard = _header_guard_name(tu)
    lines.append(f"// Header for: {tu.source_path}")
    lines.append("#pragma once")
    lines.append(f"#ifndef {guard}")
    lines.append(f"#define {guard}")
    lines.append("")
    lines.append('#include "runtime/common.h"')
    lines.append('#include "runtime/abi_mangle.h"')
    for inc in sorted(tu.includes):
        if inc.startswith('"') or inc.startswith("<"):
            lines.append(f"#include {inc}")
        else:
            lines.append(f'#include "{inc}"')
    lines.append("")
    return guard


def _member_shape_is_compile_time(cpp_arr: "CppArrayType") -> bool:
    """True when a struct member array's shape is a compile-time fact.

    The same question ``type_mapping._array_shape_is_compile_time`` answers,
    asked here because the emitter must choose the DECLARATION and the
    authority lives in the type layer.  A member whose shape qualifies is
    inline storage (``farrs``); one whose extent is unknown (an ALLOCATABLE
    member's deferred shape, recorded as the ``"0"`` marker) keeps the
    runtime-extent container.
    """
    if getattr(cpp_arr, 'is_assumed_shape', False):
        return False
    for e in cpp_arr.extents:
        t = str(e).strip()
        if not t.isdigit() or int(t) <= 0:
            return False
    for b in (getattr(cpp_arr, 'lower_bounds', []) or []):
        s = str(b).strip()
        if not (s.lstrip("-").isdigit() and s.lstrip("-") != ""):
            return False
    return True


def _member_init_fits_inline_storage(m: Any) -> bool:
    """Can this member's default initializer fill inline (``farrs``) storage?

    ``farrs`` is an AGGREGATE whose only member is the element buffer, so it
    accepts an element list (``= {2, 4, 6}``) directly and a scalar broadcast
    through ``farrs::filled(v)`` (when ``init_is_scalar_fill`` is set).
    Anything else the initializer could be is an ARRAY VALUE, and an aggregate
    has no constructor to take one:
    ``character :: c(3) = transfer('abc','z',3)`` produced "could not convert
    'f2c::arr<f2c::fstring<1>, 1>' to 'f2c::farrs<f2c::fstring<1>, 3, 1>'"
    (measured: gap_dg_pr83864).

    ``farrs`` deliberately has no constructor — a user-declared one would
    make it a non-aggregate and the element-list form would stop working,
    which is why array-valued initializers stay on the runtime-extent
    container, whose ``to_arr`` constructor takes the value (``arr``'s, stated
    for exactly this assignment).

    The test is on the structured initializer node (or its pre-rendered text
    when ``m.init`` is used): a scalar fill is marked by
    ``m.init_is_scalar_fill``; a braced list arrives as a
    :class:`CppInitializerList`, a :class:`CppLiteral` holding ``{...}``, or a
    pre-rendered string ``= {2, 4, 6}``.  Anything else — a call, a name — is
    an array value.
    """
    if getattr(m, "init_is_scalar_fill", False):
        return True
    if m.init_expr is not None:
        if isinstance(m.init_expr, CppInitializerList):
            return True
        v = getattr(m.init_expr, 'value', None)
        return isinstance(v, str) and v.lstrip().startswith("{")
    text = m.init or ""
    return (not text) or text.lstrip().startswith("{")


def _member_raw_init_text(m: Any, emit_type: Any) -> str:
    """The rendered default-initializer expression of one struct member, or ``""``.

    A member's default initializer arrives in one of two forms (the same
    split ``CppVarDecl`` uses): a pre-rendered string (a literal — ``2``,
    ``true``) or a typed expression whose spelling the emitter owns.  The
    expression form is what a procedure-pointer component's default needs —
    the code address of the procedure it names, spelled by the ABI symbol
    authority (``reinterpret_cast<void*>(&F2C_ABI_MODULE(mod, proc))``) —
    and it is the reason this is not just ``m.init``.
    """
    if m.init_expr is not None:
        return str(m.init_expr.render(emit_type))
    if m.init:
        return str(m.init)
    return ""


def _owning_value_type(t: CppArrayType) -> CppType:
    """The C++ type a component's VALUE has, when it differs from ``t``.

    Same element and rank, without the native-ABI marker that made the member
    a descriptor.  Built as a node, not by editing rendered text.
    """
    return CppArrayType(element_type=t.element_type, extents=list(t.extents))


def _structure_ctor_members(sd: CppStructDef,
                            ) -> Optional[List[Tuple[CppStructMember, CppType]]]:
    """(member, defaulted-parameter type) pairs for a struct's constructor.

    ``None`` when this struct must stay an AGGREGATE — i.e. whenever a braced
    list of its components already initializes it, which is the case unless a
    member cannot be initialized from its component's VALUE.

    A Fortran structure constructor (``a((/1,2,3,4/))``) is emitted as a
    braced list of its component values (``x(1) = {{1,2,3,4}}``), and in a
    conversion context a braced list initializes the target's members — no
    other spelling exists: ``S{...}`` and ``S({...})`` are the same
    initialization, and a parenthesized one is C++20, not C++17.  One member
    kind cannot be initialized at all: an ALLOCATABLE array component's C++
    member is the native-Fortran DESCRIPTOR mirror (``owning_descriptor`` →
    ``f2c::array<T,N,f2c::abi>``).  A descriptor IS the array's allocation
    state, a POD whose first field is the data pointer, and it takes a VALUE
    only through its ``operator=`` overloads — never through a constructor.
    So ``{1,2,3,4}`` was read as descriptor FIELD values ("invalid conversion
    from 'int' to 'void*'") and, with no constructor to fall back on, the
    struct-level list was rejected outright.

    A user-declared constructor is what makes a conversion context work, and
    its parameter is the component's VALUE type — the OWNING container for a
    descriptor member (``f2c::array<T>``), the declared type for every other.
    The owning form is the right default, not the descriptor's: a component
    value that is an array CONSTRUCTOR or a whole-array expression
    (``a((/1,2,3,4/))``) is that container.  A component value that IS an
    ALLOCATABLE array (``t(ia)``) is a descriptor instead — and it needs no
    declaration of its own: the parameter is a template argument, so that
    value deduces its OWN type and the component's assignment takes it.
    Declaring a second overload for it would cost a non-aggregate struct where
    none is needed (``gap_dg_alloc_comp_constructor_7``: the type's only
    assignment uses a keyword actual, leaving the list at ``{1}``).

    Emitted only where a member needs it: a user-declared constructor makes a
    class a NON-aggregate (C++17 [dcl.init.aggr]/1), so declaring one on the
    structs whose all-scalar components already brace-initialize would take
    away the initialization they are built with today.  A member that is a
    STRUCT which has itself become non-aggregate costs nothing either way —
    the enclosing type is no longer an aggregate in that case regardless.

    ``None`` too when any member is a raw C array (``array_extents``): such a
    member cannot be a parameter (it decays to a pointer) and cannot be
    assigned to, so there is no constructor to write — the struct keeps
    today's spelling.
    """
    if not sd.members:
        return None
    params: List[Tuple[CppStructMember, CppType]] = []
    array_member = False
    for m in sd.members:
        if m.guarded_arms is not None:
            return None
        if m.array_extents:
            return None
        t = m.type
        if isinstance(t, CppArrayType) and t.owning_descriptor:
            array_member = True
            params.append((m, _owning_value_type(t)))
        else:
            # A CONTAINER array member (inline ``farrs`` storage included)
            # needs the constructor for the same reason a descriptor does: a
            # component VALUE that is an array — a whole-array name, an
            # expression — cannot initialize the member in a braced list,
            # whose elements would instead become the container's own
            # elements (measured: gap_dg_subref_array_pointer_2's
            # ``t2(a1, 2, 'abc')`` read as ``float``-from-``array<float,2>``).
            # Only intrinsic assignment takes such a value (F2018 10.2.1.3),
            # which is what the constructor's body performs.  A constructor
            # costs nothing for a component written as an ELEMENT list: a
            # braced-init-list is a non-deduced context, so the template is
            # not a candidate there and aggregate initialization still runs.
            if isinstance(t, CppArrayType) and t.extents:
                array_member = True
            # A deferred-length ALLOCATABLE CHARACTER component
            # (``f2c::fortran_char``) is the SCALAR descriptor and has the
            # same property: it takes a value only through ``operator=``,
            # never through a constructor.  A struct containing one cannot
            # stay an aggregate either — ``stuff{"Xe"}`` aggregate-initialized
            # the descriptor OBJECT itself, and there is no constructor from
            # a string ("could not convert 'const char [3]' to
            # 'f2c::fortran_char'"; measured: gap_dg_pr82774's ``stuff('Xe')``
            # and gap_dg_array_reference_2's ``foo('12')``).
            # ``is_scalar_descriptor_type`` is the ONE predicate for that form.
            if isinstance(t, CppStringType) and t.deferred and t.allocatable:
                array_member = True
            # A deferred-length ALLOCATABLE CHARACTER COMPONENT is split record
            # storage (``char_component_storage``); a component VALUE can only
            # reach it through the ``char_component_ref`` adapter's
            # assignment, never through aggregate initialization of the
            # storage struct.  A constructor is what installs that per-value
            # assignment (see ``_emit_structure_ctor``).
            if getattr(t, 'component_storage', False):
                array_member = True
            if m.is_allocatable and isinstance(t, CppTemplateType) and t.kind in (KIND_CLASS_DESC, KIND_POLY):
                array_member = True
            params.append((m, t))
    return params if array_member else None


_OMITTED_TAG = "_f2c_struct_ctor_omitted_t"


def _qualify_self_named_type(type_text: str, member: str,
                             other_members: Tuple[str, ...] = ()) -> str:
    """Qualify a type name that a MEMBER of the same class would hide.

    ``ptr_array<t> t`` is rejected by C++ ([basic.scope.class]: a declaration
    must not change the meaning of a name it used), while ``ptr_array<::t>
    t`` is the same type found in the enclosing scope and is accepted.  Only
    a WHOLE-TYPE-NAME occurrence is rewritten, so an unrelated substring of a
    longer identifier is untouched.

    *member* is the member being declared; *other_members* are the names the
    class has ALREADY declared (or injects) before it.  A member name hides
    any enclosing-scope name for the rest of the class body
    ([basic.scope.class]/2), so every one of them can capture a type spelled
    in a later member's declaration — not just the member's own name.  The
    case that is not hypothetical is the EXTENDS parent component: the
    injected member carries the PARENT TYPE's name, so the very next
    ``scalar_ptr<parent>`` component would find the member instead of the
    type (measured: gap_dg_allocate_with_source_25's ``bar_t``, "invalid use
    of non-static data member 'bar_t::foo_t'").  ``::`` names the enclosing
    namespace's type, which is where every generated struct is defined.
    """
    for name in ((member,) + other_members):
        if not name or name not in type_text:
            continue
        type_text = re.sub(r"(?<![\w:])" + re.escape(name) + r"(?![\w:])",
                           "::" + name, type_text)
    return type_text


def _ext_struct_guard_name(sd: CppStructDef, prefix: str) -> str:
    """Include-guard macro for an external-module derived-type stub."""
    mod = safe_ident(sd.module.lower()) if sd.module else ""
    if mod:
        return f"{prefix}_{mod}_{sd.name}"
    return f"{prefix}_{sd.name}"


def _emit_struct_defs(tu: CppTranslationUnit, lines: List[str]) -> None:
    """Emit struct definitions into the header lines."""
    if not tu.struct_defs:
        return
    # A derived type's components may name a type this file DEFINES LATER:
    # a POINTER / ALLOCATABLE component is a ``scalar_ptr<T>``, whose
    # template argument only has to be declared, and Fortran's own rule
    # (F2018 7.5.1 — a type may be referenced by a component of another type
    # through a pointer or allocatable) puts no order on the two
    # declarations.  Emitting the definitions in declaration order left the
    # earlier struct naming an undeclared type ("'decay_t' was not declared
    # in this scope", measured: gap_dg_proc_ptr_comp_45, whose
    # ``decay_term_t`` holds ``scalar_ptr<decay_t>`` four structs before
    # ``decay_t`` is defined).  Declaring every type first is what C++ needs
    # and costs one line each; the definitions below are unchanged.
    for sd in tu.struct_defs:
        _alias_attr = "F2C_MAY_ALIAS " if sd.is_sequence else ""
        lines.append(f"struct {_alias_attr}{sd.name};")
    for sd in tu.struct_defs:
        ext_guard = (
            _ext_struct_guard_name(sd, "F2C_EXT_STRUCT")
            if sd.is_ext_module_stub
            else ""
        )
        if ext_guard:
            lines.append(f"#ifndef {ext_guard}")
            lines.append(f"#define {ext_guard}")
        _alias_attr = "F2C_MAY_ALIAS " if sd.is_sequence else ""
        lines.append(f"struct {_alias_attr}{sd.name}" + " {")
        # Every name the class has declared so far — the injected EXTENDS
        # parent component included — hides an enclosing-scope name of the
        # same spelling for the rest of the body ([basic.scope.class]/2).
        # The member declarations below consult this set so a type they name
        # is qualified to the global scope instead of resolving to a member.
        _declared_members: List[str] = []
        if sd.extends:
            # EXTENDS(parent) (F2018 7.5.1): a child object CONTAINS the
            # parent component, and the component's name in Fortran IS the
            # parent type's name.  The elaborated type specifier
            # (``struct X X;``) is what lets a C++ member carry its own
            # type's name — without it the declaration "changes the meaning"
            # of the injected class name and is rejected.
            _p = safe_ident(sd.extends)
            # An EMPTY parent class must stay zero-width: C++ would otherwise
            # give the member one byte and shift every following member
            # (measured: gap_empty_abstract_parent_layout).
            _z = "F2C_NO_UNIQUE_ADDRESS " if sd.extends_zero_sized else ""
            lines.append(f"    {_z}struct {_p} {_p};")
            # Intrinsic assignment to a NONPOLYMORPHIC variable copies the
            # DECLARED type's part of the value (F2018 10.2.1.3): assigning a
            # ``class(t)`` that holds a ``v`` to a ``type(t)`` copies the
            # parent component, and the same per-element conversion is what an
            # array assignment between the two element types performs.  The
            # containment encoding makes that conversion the parent member, so
            # it is stated once, here, as the type's own conversion — every
            # consumer (scalar descriptor, array element, whole-array
            # assignment) then uses the ordinary C++ conversion instead of
            # each needing to know the encoding (measured:
            # gap_dg_class_to_type_4's ``x = func3()`` with func3 returning
            # an allocated ``class(t)`` holding a ``v``, plus ``y = func4()``
            # between the array forms).
            #
            # ``::`` is required: inside the class scope the member carries
            # the parent type's name, so a bare spelling would find the
            # member.  Both the mutable and the const form are emitted — a
            # value read from a const object must convert too.
            lines.append(f"    operator ::{_p}&() {{ return {_p}; }}")
            lines.append(f"    operator const ::{_p}&() const {{ return {_p}; }}")
            _declared_members.append(_p)
        def _emit_one_member(m: CppStructMember) -> None:
            if m.guarded_arms is not None:
                for idx_arm, (directive, arm_members) in enumerate(m.guarded_arms):
                    lines.append(directive if directive.lstrip().startswith("#") else f"#if {directive}")
                    for am in arm_members:
                        _emit_one_member(am)
                lines.append("#endif")
                return
            mname = safe_ident(m.name)
            cpp_arr = m.type if isinstance(m.type, CppArrayType) else None
            if (cpp_arr is not None and cpp_arr.extents
                    and not m.array_extents
                    and _member_shape_is_compile_time(cpp_arr)
                    and _member_init_fits_inline_storage(m)):
                _lbs = [str(b).strip() for b in (cpp_arr.lower_bounds or [])]
                _spec = ", ".join(
                    [str(e).strip() for e in cpp_arr.extents]
                    + (_lbs if len(_lbs) == len(cpp_arr.extents)
                       else ["1"] * len(cpp_arr.extents)))
                from alforce.abi.names import farrs_type_name
                _ftype = _qualify_self_named_type(
                    farrs_type_name(emit_type(cpp_arr.element_type), _spec),
                    mname, tuple(_declared_members))
                raw_init = _member_raw_init_text(m, emit_type)
                if m.init_is_scalar_fill and raw_init:
                    init = f" = {_ftype}::filled({raw_init})"
                else:
                    init = f" = {raw_init}" if raw_init else ""
                lines.append(f"    {_ftype} {mname}{init};")
                _declared_members.append(mname)
                return
            mtype = emit_type(m.type)
            mtype = _qualify_self_named_type(mtype, mname,
                                             tuple(_declared_members))
            raw_init = _member_raw_init_text(m, emit_type)
            if (m.init_is_scalar_fill and raw_init
                    and cpp_arr is not None and cpp_arr.extents
                    and not m.array_extents):
                dim_args = ", ".join(cpp_arr.extents)
                if len(cpp_arr.extents) == 1:
                    fill_ctor = f"{mtype}({dim_args}, {raw_init})"
                else:
                    fill_ctor = (f"{mtype}(std::array<int, {len(cpp_arr.extents)}>"
                                 f"{{{dim_args}}}, {raw_init})")
                _lbs = [str(b).strip() for b in (cpp_arr.lower_bounds or [])]
                non_default_lbs = [
                    (dim_idx, lb)
                    for dim_idx, lb in enumerate(_lbs)
                    if dim_idx < len(cpp_arr.extents) and lb and lb != "1"
                ]
                if non_default_lbs:
                    lb_sets = " ".join(
                        f"_f2c_a.set_lbound({dim_idx}, {lb});"
                        for dim_idx, lb in non_default_lbs
                    )
                    init = (f" = []() {{ {mtype} _f2c_a = {fill_ctor}; "
                            f"{lb_sets} return _f2c_a; }}()")
                else:
                    init = f" = {fill_ctor}"
            else:
                init = f" = {raw_init}" if raw_init else ""
            _z = "F2C_NO_UNIQUE_ADDRESS " if m.is_zero_sized else ""
            if m.array_extents:
                lines.append(
                    f"    {mtype} {mname}[{']['.join(m.array_extents)}]{init};")
            else:
                lines.append(f"    {_z}{mtype} {mname}{init};")
            _declared_members.append(mname)

        for m in sd.members:
            _emit_one_member(m)
        # A deferred-length ALLOCATABLE CHARACTER component stores its LENGTH
        # in a hidden word at the END of the record, not inside the component
        # (gcc/fortran resolve.cc ``resolve_fl_derived0``): gfortran puts the
        # data pointer at the component's declared position and hoists the
        # length here, after every declared component, in declaration order.
        # ifx instead stores one 48-byte rank-0 descriptor inline, so for it
        # this word is STATIC — it changes no layout and exists only so the
        # adapter's ``(rec.member, rec._member_length)`` argument list spells
        # the same text under both ABIs.
        def _emit_len_word(ln: str) -> None:
            # ifx stores the whole rank-0 descriptor inline, so its length
            # word is STATIC (no layout change); the argument list of the
            # adapter spells the same text under both ABIs.
            lines.append("#ifdef F2C_ABI_IFORT")
            lines.append(f"    static constexpr size_t {ln} = 0;")
            lines.append("#else")
            lines.append(f"    size_t {ln} = 0;")
            lines.append("#endif")

        def _emit_char_comp_lens(members: List[CppStructMember]) -> None:
            for m in members:
                if m.guarded_arms is not None:
                    # A component under a CPP-conditional arm emits its
                    # storage member inside the arm; its length word must
                    # follow it into the SAME arm or the generated access
                    # names a member that does not exist.  The arms form ONE
                    # ``#if/#else/...#endif`` chain, closed once — the same
                    # shape ``_emit_one_member`` uses.
                    for directive, arm_mems in m.guarded_arms:
                        lines.append(
                            directive if directive.lstrip().startswith("#")
                            else f"#if {directive}")
                        _emit_char_comp_lens(arm_mems)
                    lines.append("#endif")
                    continue
                if (isinstance(m.type, CppStringType)
                        and getattr(m.type, 'component_storage', False)):
                    from alforce.type_mapping import char_component_len_member_name
                    _emit_len_word(char_component_len_member_name(safe_ident(m.name)))

        _emit_char_comp_lens(sd.members)
        _emit_component_copy_assign(sd, lines)
        _emit_structure_ctor(sd, lines)
        lines.append("};")
        if ext_guard:
            lines.append(f"#endif // {ext_guard}")
        lines.append("")
    _emit_poly_parents(tu, lines)


def _emit_poly_parents(tu: CppTranslationUnit, lines: List[str]) -> None:
    """Declare each derived type's EXTENDS parent to the polymorphic runtime.

    The runtime's dynamic-type token carries its EXTENDS chain as the type
    DECLARATION's own trait — ``poly_parent<T>``, defaulted to ``void`` — so
    ``CLASS IS (parent)`` matches an object whose dynamic type is a child
    (F2018 11.1.3.3).  The chain is a fact about the declaration, which is
    why it is emitted here beside the struct and not spelled at any call
    site.  A root type needs no specialization: the default already says it
    extends nothing.

    The same trait carries the type's BINDING TABLE, which is what a
    reference through a ``DEFERRED`` binding dispatches on (F2018 R446 with
    15.5.2.4).  A binding is NOT a C++ field, so the table states a name and
    an address, and both come from this declaration: the binding's own name
    and the target procedure's ABI symbol.  A DEFERRED binding is skipped —
    it names an interface, not a procedure of this code, and its implementor
    is exactly what the dispatch looks up in the object's own type.

    These specializations target primary templates declared in
    ``runtime/f2c_class_desc.h``, which ``runtime/common.h`` skips when
    ``F2C_NO_POLY`` is defined; they are therefore guarded by
    ``#ifndef F2C_NO_POLY`` to match ``runtime/common.h``.
    """
    by_name: Dict[str, CppStructDef] = {
        _sd.name.lower(): _sd for _sd in tu.struct_defs}
    poly_lines: List[str] = []
    for sd in tu.struct_defs:
        sd_poly_lines: List[str] = []
        has_guarded_bindings = False

        def _collect_poly_binding_lines(bindings_seq: Sequence[CppStructBinding]) -> List[str]:
            nonlocal has_guarded_bindings
            out: List[str] = []
            for b in bindings_seq:
                if b.guarded_arms is not None:
                    arm_results = [
                        (directive, _collect_poly_binding_lines(arm_bs))
                        for directive, arm_bs in b.guarded_arms
                    ]
                    if all(not arm_lines for _, arm_lines in arm_results):
                        continue
                    has_guarded_bindings = True
                    if (
                        len(arm_results) >= 2
                        and arm_results[-1][0].lstrip().startswith("#else")
                        and not arm_results[-1][1]
                    ):
                        arm_results.pop()
                    for directive, arm_lines in arm_results:
                        dir_line = directive if directive.lstrip().startswith("#") else f"#if {directive}"
                        out.append(dir_line)
                        out.extend(arm_lines)
                    out.append("#endif")
                    continue
                if not b.name or b.generics:
                    continue
                if getattr(b, 'deferred', False):
                    out.append('            {"%s", nullptr},' % b.name.lower())
                    continue
                if not b.target:
                    continue
                addr: CppExpression
                if b.target_abi_symbol:
                    addr = CppReinterpretCast(
                        target_type="void*",
                        inner=CppAddrOf(inner=CppVariableRef(name=b.target_abi_symbol)),
                    )
                else:
                    from alforce.abi.call_lowering import named_procedure_address
                    addr = named_procedure_address(
                        b.target, getattr(b, "target_module", "") or ""
                    )
                out.append('            {"%s", %s},' % (b.name.lower(),
                                                        addr.render(emit_type)))
            return out

        flat = _collect_poly_binding_lines(sd.bindings)
        if flat:
            if has_guarded_bindings:
                entries = (
                    "        static const f2c::poly_binding _t[] = {\n"
                    + "".join(f"{e}\n" for e in flat)
                    + '            {"", nullptr}\n'
                    + "        };\n")
                sd_poly_lines.append(
                    f"namespace f2c {{ template<> struct poly_bindings<::{sd.name}> {{ "
                    f"static const poly_binding* table(size_t& n) {{\n"
                    f"{entries}        n = (sizeof(_t) / sizeof(_t[0])) - 1; return _t; }} }}; }}")
            else:
                entries = (
                    "        static const f2c::poly_binding _t[] = {\n"
                    + "".join(f"{e}\n" for e in flat)
                    + "        };\n")
                sd_poly_lines.append(
                    f"namespace f2c {{ template<> struct poly_bindings<::{sd.name}> {{ "
                    f"static const poly_binding* table(size_t& n) {{\n"
                    f"{entries}        n = sizeof(_t) / sizeof(_t[0]); return _t; }} }}; }}")
        has_scalar_fin = _poly_final_has(sd, by_name)
        has_array_fin = _poly_final_array_has(sd, by_name)
        if has_scalar_fin or has_array_fin:
            sd_poly_lines.append(
                f"namespace f2c {{ template<> struct poly_final<::{sd.name}> {{ "
                f"static void scalar(void* p) "
                f"{{ {_poly_final_body(sd, by_name)} }} "
                f"static constexpr bool has = "
                f"{'true' if has_scalar_fin else 'false'}; "
                f"{_poly_final_array_member(sd, by_name)} }}; }}")
        if sd.module:
            ft_name = sd.fortran_name or sd.name
            vtab_sym = DEFAULT_TARGET.gfortran_vtab_symbol(sd.module, ft_name)
            gfortran_type_name = DEFAULT_TARGET.gfortran_unique_type_string(
                sd.module, ft_name)
            ifort_name = DEFAULT_TARGET.ifort_dyntype_name(sd.module, ft_name)
            sd_poly_lines.extend([
                "#ifdef F2C_ABI_IFORT",
                f'namespace f2c {{ template<> struct poly_ifort_type_name<::{sd.name}> '
                f'{{ static const char* value() {{ return "{ifort_name}"; }} }}; }}',
                "#else",
                f'extern "C" {{ extern const char {vtab_sym} __attribute__((weak)); }}',
                f"namespace f2c {{ template<> struct poly_native_vtab<::{sd.name}> "
                f"{{ static const void* ptr() {{ return static_cast<const void*>(&{vtab_sym}); }} }}; }}",
                f'namespace f2c {{ template<> struct poly_gfortran_type_name<::{sd.name}> '
                f'{{ static const char* value() {{ return "{gfortran_type_name}"; }} }}; }}',
            ])
            if flat and sd.gfortran_vtab_order:
                names = ", ".join(f'"{n}"' for n in sd.gfortran_vtab_order)
                sd_poly_lines.append(
                    f"namespace f2c {{ template<> struct poly_gfortran_binding_order<::{sd.name}> "
                    f"{{ static const char* const* names(size_t& n) {{ "
                    f"static const char* const _n[] = {{{names}}}; "
                    f"n = sizeof(_n) / sizeof(_n[0]); return _n; }} }}; }}")
            sd_poly_lines.append("#endif")
        if sd.extends:
            sd_poly_lines.append(
                f"namespace f2c {{ template<> struct poly_parent<::{sd.name}> "
                f"{{ using type = ::{sd.extends}; }}; }}")
        if not sd_poly_lines:
            continue
        if sd.is_ext_module_stub:
            poly_guard = _ext_struct_guard_name(sd, "F2C_EXT_POLY")
            poly_lines.append(f"#ifndef {poly_guard}")
            poly_lines.append(f"#define {poly_guard}")
            poly_lines.extend(sd_poly_lines)
            poly_lines.append(f"#endif // {poly_guard}")
        else:
            poly_lines.extend(sd_poly_lines)
    native_types = list(dict.fromkeys(
        sd.name for sd in tu.struct_defs if sd.module))
    if native_types:
        # A native TYPE's token registers its compiler vtab/dyntype, and
        # ``resolve_poly_tag`` resolves a descriptor's native type_info only
        # through that registration.  Template tokens are built lazily, so a
        # type named only in an imported module (never named by a guard or a
        # value in this TU) would otherwise never register its native vtab,
        # and SELECT TYPE over a native actual of that dynamic type would
        # take the "unregistered foreign tag" abort instead of CLASS DEFAULT
        # (F2018 11.1.3.3).  Registration is a fact about the type
        # DECLARATION in this TU, not about the call sites that happen to
        # mention it, so instantiate every module type's token once here.
        # The registrar template lives in the runtime; each header gets its
        # own instance identifier (its include guard) so two headers with
        # module types can be included in one translation unit.
        type_args = ", ".join(f"::{name}" for name in native_types)
        inst = f"_f2c_poly_register_native_types_{_header_guard_name(tu)}"
        poly_lines.extend([
            f"static const f2c::poly_register_native_types<{type_args}> {inst};",
        ])
    if poly_lines:
        lines.append(f"#ifndef {POLY_OPT_OUT_MACRO}")
        lines.extend(poly_lines)
        lines.append(f"#endif // {POLY_OPT_OUT_MACRO}")
        lines.append("")


def _poly_final_body(sd: CppStructDef, by_name: Dict[str, "CppStructDef"]
                     ) -> str:
    """The body of the type's ``poly_final<T>::scalar`` hook."""
    from alforce.abi.target import DEFAULT_TARGET
    calls: List[str] = []
    if sd.scalar_final:
        calls.append(DEFAULT_TARGET.call_symbol(
            sd.scalar_final, sd.scalar_final_module or "") + "(p);")
    for m in sd.members:
        if m.is_allocatable or m.is_proc_component or m.array_extents:
            continue
        if isinstance(m.type, CppNamedType):
            comp_sd = by_name.get(m.type.name.lower())
            if comp_sd is not None and _poly_final_has(comp_sd, by_name):
                mname = safe_ident(m.name)
                calls.append(
                    f"::f2c::poly_final<::{comp_sd.name}>::scalar("
                    f"static_cast<void*>(&static_cast<::{sd.name}*>(p)->{mname}));"
                )
    parent = by_name.get((sd.extends or "").lower())
    if parent is not None:
        calls.append(f"::f2c::poly_final<::{parent.name}>::scalar("
                     f"static_cast<void*>(static_cast<::{parent.name}*>(p)));")
    return " ".join(calls) if calls else "(void)p;"


def _poly_final_array_member(sd: CppStructDef,
                             by_name: Dict[str, "CppStructDef"]) -> str:
    """The ``array`` half of the type's ``poly_final`` specialization.

    F2018 7.5.6.2(1)(1) selects a final subroutine by RANK FIRST: an array
    entity takes the rank-matching one when its type declares one, and only
    falls back to an elemental/scalar final otherwise.  A type may declare ONE
    FINAL PER RANK, so the hook takes the entity's rank and dispatches — the
    rank is the entity's own, a run-time fact this static table cannot know.

    Returns "ran something" so the runtime knows whether to fall back.

    ``has_array = false`` and no dispatch when neither this type nor any
    ancestor declares an array-shaped final, which is every type whose finals
    are all scalar or elemental.
    """
    if not _poly_final_array_has(sd, by_name):
        return ("static bool array(void*, const ptrdiff_t*, const ptrdiff_t*, "
                "int) { return false; } "
                "static constexpr bool has_array = false;")
    from alforce.abi.target import DEFAULT_TARGET
    # The final subroutine takes ONE dummy (F2018 R454), and that dummy is
    # the rank-``r`` entity — so the array-shaped actual is described by the
    # (data, rank, extents, lbs) the hook was handed.  Spelled through the
    # runtime's descriptor builder, the same one a declared-type call site
    # emits, so the dynamic path cannot pass a differently-shaped object.
    # A rank-N final takes the entity as ONE dummy of rank N, and the ABI for
    # an assumed-shape array dummy is a DESCRIPTOR — so each arm builds the
    # descriptor for that rank from the (data, extents, lbs) it was handed,
    # exactly as a declared-type call site builds it (``from_span``, which
    # also states the polymorphic element's byte step).
    #
    # The arm does NOT return: F2018 7.5.6.2(2)(3) runs the entity's own
    # final and THEN the parent component's, so the two are SEQUENTIAL, not
    # alternatives.  Returning from the rank arm skipped the parent's final
    # (measured: gap_dg_finalize_38's ``deallocate (MyClassArray)`` over
    # ``complicated`` elements ran destructor4 and never destructor2 —
    # final_count 1 where the case expects 2).
    arms = " ".join(
        f"if (r == {rank}) {{ "
        f"auto _d = f2c::array<::{sd.name}, {rank}, f2c::abi>::from_span("
        f"static_cast<::{sd.name}*>(p), "
        f"*reinterpret_cast<const ptrdiff_t(*)[{rank}]>(e), "
        f"*reinterpret_cast<const ptrdiff_t(*)[{rank}]>(l), "
        f"static_cast<ptrdiff_t>(span)); "
        f"{DEFAULT_TARGET.call_symbol(proc, sd.array_finals_module or '')}"
        f"(&_d); _ran = true; }}"
        for proc, rank in (sd.array_finals or []) if rank > 0)
    parent = by_name.get((sd.extends or '').lower())
    parent_arm = ""
    if parent is not None and _poly_final_array_has(parent, by_name):
        parent_arm = (
            f"if (::f2c::poly_final<::{parent.name}>::array("
            f"static_cast<void*>(static_cast<::{parent.name}*>(p)), e, l, r, "
            f"span)) {{ _ran = true; }} ")
    return (f"static bool array(void* p, const ptrdiff_t* e, "
            f"const ptrdiff_t* l, int r, size_t span) "
            f"{{ bool _ran = false; {arms}"
            f" {parent_arm} return _ran; }} "
            f"static constexpr bool has_array = true;")


def _poly_final_array_has(sd: CppStructDef,
                          by_name: Dict[str, "CppStructDef"]) -> bool:
    """Whether the array-final chain through *sd* runs anything at all."""
    if sd.array_finals:
        return True
    seen: set = set()
    cur: Optional[CppStructDef] = sd
    while cur is not None and cur.name.lower() not in seen:
        seen.add(cur.name.lower())
        cur = by_name.get((cur.extends or '').lower())
        if cur is not None and cur.array_finals:
            return True
    return False


def _poly_final_has(sd: CppStructDef, by_name: Dict[str, "CppStructDef"],
                    _seen: Optional[Set[str]] = None) -> bool:
    """Whether ``sd`` or any ancestor or by-value component declares a scalar final."""
    seen: set = set(_seen or ())
    cur: Optional[CppStructDef] = sd
    while cur is not None and cur.name.lower() not in seen:
        seen.add(cur.name.lower())
        if cur.scalar_final:
            return True
        for m in cur.members:
            if m.is_allocatable or m.is_proc_component or m.array_extents:
                continue
            if isinstance(m.type, CppNamedType):
                comp_sd = by_name.get(m.type.name.lower())
                if comp_sd is not None and comp_sd.name.lower() not in seen:
                    if _poly_final_has(comp_sd, by_name, seen):
                        return True
        cur = by_name.get((cur.extends or "").lower())
    return False


def _emit_component_copy_assign(sd: CppStructDef, lines: List[str]) -> None:
    """Emit the type's copy assignment when an ALLOCATABLE ARRAY component
    makes the compiler-generated one state the wrong rule.

    F2018 10.2.1.3 p2: in an intrinsic assignment to a derived type, each
    ALLOCATABLE component is DEALLOCATED unconditionally and re-allocated
    "with the same bounds" as the corresponding component of expr — unlike a
    whole allocatable VARIABLE, which is reallocated only when its shape
    differs and otherwise keeps its own bounds (p3).  The member's own
    ``operator=`` states the VARIABLE rule, so a memberwise copy leaves the
    component at its old bounds whenever the extents happen to conform:
    ``x = struct_(ia(:))`` with ``x%ib`` allocated ``-1:2`` kept ``-1:2``
    where the value's bounds are ``1:4`` (measured:
    gap_dg_alloc_comp_bounds_1's STOP 5).

    Stated once, here, because this is the type's definition — the one place
    that knows which of ITS members are such components.  ``assign_component``
    is the descriptor's component entry point; every other member keeps the
    ordinary assignment the compiler would have generated.
    """
    def _iter_members(members: List[CppStructMember]) -> List[CppStructMember]:
        flat: List[CppStructMember] = []
        for mem in members:
            if mem.guarded_arms is not None:
                for _d, arm_mems in mem.guarded_arms:
                    flat.extend(_iter_members(arm_mems))
            else:
                flat.append(mem)
        return flat

    all_members = _iter_members(sd.members)
    desc_members = [m for m in all_members
                    if m.is_allocatable
                    and isinstance(m.type, CppArrayType)
                    and m.type.owning_descriptor and not m.array_extents]
    ptr_desc_members = [m for m in all_members
                        if not m.is_allocatable
                        and isinstance(m.type, CppArrayType)
                        and m.type.owning_descriptor and not m.array_extents]
    ptr_members = [m for m in all_members
                   if not m.is_allocatable
                   and isinstance(m.type, CppTemplateType)
                   and m.type.kind == KIND_SCALAR_PTR
                   and not m.array_extents]
    char_comp_members = [m for m in all_members
                         if isinstance(m.type, CppStringType)
                         and getattr(m.type, 'component_storage', False)]
    if not desc_members and not ptr_desc_members and not ptr_members and not char_comp_members:
        return
    parent = safe_ident(sd.extends) if sd.extends else ""
    lines.append(f"    {sd.name}& operator=(const {sd.name}& _f2c_rhs) {{")
    lines.append("        if (this == &_f2c_rhs) return *this;")
    if parent:
        lines.append(f"        {parent} = _f2c_rhs.{parent};")
    desc_names = {m.name for m in desc_members}
    ptr_desc_names = {m.name for m in ptr_desc_members}
    ptr_names = {m.name for m in ptr_members}
    char_comp_names = {m.name for m in char_comp_members}

    def _emit_assign_member(m: CppStructMember) -> None:
        if m.guarded_arms is not None:
            for directive, arm_mems in m.guarded_arms:
                lines.append(directive if directive.lstrip().startswith("#") else f"#if {directive}")
                for am in arm_mems:
                    _emit_assign_member(am)
            lines.append("#endif")
            return
        mname = safe_ident(m.name)
        if m.name in desc_names:
            lines.append(
                f"        {mname}.assign_component(_f2c_rhs.{mname});")
        elif m.name in ptr_desc_names:
            lines.append(
                f"        {mname}.rebind_from(_f2c_rhs.{mname});")
        elif m.name in ptr_names:
            lines.append(f"        {mname}.bind_ptr(_f2c_rhs.{mname});")
        elif m.name in char_comp_names:
            # A deferred-length ALLOCATABLE CHARACTER component copies through
            # its access adapter, which routes to ``fortran_char``'s own
            # assignment rule and republishes the split {data,len} record
            # storage (a raw member ``=`` would copy only the storage struct
            # and silently drop the hoisted length).
            from alforce.type_mapping import char_component_ref_type_name
            from alforce.type_mapping import char_component_len_member_name
            _ln = char_component_len_member_name(mname)
            _ref = char_component_ref_type_name()
            lines.append(
                f"        {_ref}({mname}, {_ln}) = "
                f"{_ref}(_f2c_rhs.{mname}, _f2c_rhs.{_ln});")
        elif m.array_extents:
            # An explicit-shape member array is a C array: no assignment
            # operator exists for it, and a Fortran type with one cannot be
            # assigned as a whole either — reached only if a program does,
            # which the compiler-generated copy would have refused too.
            return
        else:
            lines.append(f"        {mname} = _f2c_rhs.{mname};")

    for m in sd.members:
        _emit_assign_member(m)
    lines.append("        return *this;")
    lines.append("    }")
    if char_comp_members:
        # A deferred-length CHARACTER component's storage is a POD pointer
        # (plus the hoisted length), so the COMPILER-generated copy
        # constructor would SHALLOW-copy it — aliasing the buffer between two
        # records, unlike the previous ``fortran_char`` member whose own copy
        # constructor deep-copied.  Fortran copy-initialization
        # (``type(t) :: b = a``) means the same component copy as
        # assignment, so state it: default-construct (the in-class ``= {}``
        # leaves every component unallocated) then assign through the
        # adapter, exactly as ``operator=`` does.
        # Declaring a copy constructor suppresses the implicit default one;
        # ``_emit_structure_ctor`` only re-declares ``T() = default;`` when
        # ``_structure_ctor_members(sd)`` is not None.
        if _structure_ctor_members(sd) is None:
            lines.append(f"    {sd.name}() = default;")
        lines.append(f"    {sd.name}(const {sd.name}& _f2c_rhs) {{")
        lines.append("        *this = _f2c_rhs;")
        lines.append("    }")


def _emit_structure_ctor(sd: CppStructDef, lines: List[str]) -> None:
    """Emit the struct's structure-constructor, when it needs one.

    See ``_structure_ctor_members`` for why one is needed and which members
    decide it.

    TWO properties of the emitted constructor are not cosmetic; both were
    measured against the real generated headers, and the third follows from
    the descriptors' API:

    * It is a TEMPLATE with a defaulted parameter per member.  A template
      constructor is never a copy constructor (C++17 [class.copy.ctor]/2), so
      a copy stays a copy.  More importantly, a braced-init-list argument is a
      NON-DEDUCED context: ``{expr}`` deduces (either array spelling, so the
      component's own assignment picks the right one) while ``{0}`` does NOT
      deduce and the constructor is simply not a candidate — which is what a
      list that cannot be a component value must do.  Admitting it would turn
      a compile error into a silent scatter-assignment into a descriptor.
    * Every parameter's default is the OMITTED TAG, and the body ASSIGNS only
      the components whose parameter is not that tag.  A braced list may stop
      EARLY by design — ``struct_ctor.ordered_component_values`` stops the
      trailing run so those components keep the values they declare — and the
      difference between "omitted" and "given an empty value" is semantic for
      an ALLOCATABLE component: omitted means UNALLOCATED (F2018 7.4.4.1),
      while an empty value would mean allocated with size 0.  Giving the
      parameter the member's own default text instead gets the compile right
      and the state wrong (measured: ``type(A) :: Me = A(X=1)`` started
      reporting ``Me%z`` allocated).  A character-coded sentinel cannot stand
      in for the tag: it would collide with a real component value.
    * The body INSTALLS each component, rather than a member-initializer list.
      A member-initializer list CONSTRUCTS, and the descriptor mirror has no
      constructor from a value — ``operator=`` is its only path in, and it is
      also exactly the intrinsic assignment F2018 10.2.1.3 gives a structure
      constructor's component.  The in-class initializers have already run by
      then; for a descriptor that is a zeroing (``= {}``, the unallocated
      state), so the assignment that follows frees nothing and allocates what
      the value holds.

    The parameters carry a ``_f2c_v`` prefix: they are in the member scope, so
    a parameter named like its own component would shadow it.
    """
    params = _structure_ctor_members(sd)
    if params is None:
        return
    # Declared alongside the template: a user-declared constructor suppresses
    # the implicit default one, and the struct is default-constructed in as
    # many places as it is constructed from a list.  It does not compete with
    # the template for ``T v = {}`` — a braced-init-list argument is a
    # non-deduced context, so the template is not a candidate there and the
    # default constructor is chosen even though the template's parameters all
    # have defaults.
    lines.append(f"    {sd.name}() = default;")
    lines.append("    template <"
                 + ", ".join(f"typename _T{i} = {_OMITTED_TAG}"
                             for i in range(len(params)))
                 + ">")
    args = [f"_T{i} _f2c_v{i} = {{}}" for i in range(len(params))]
    parent = bool(sd.extends)
    if parent:
        # The parent parameter's type is FIXED, not a template parameter: a
        # braced-init-list argument is a non-deduced context (C++17
        # [temp.deduct.call]/1), so a template parameter there would make the
        # constructor a non-candidate for ``v{{99}, rr}`` — the exact failing
        # spelling.  It is spelled with the elaborated specifier because the
        # parent MEMBER carries the parent type's name inside this class scope
        # (``struct t t;``), so a bare ``t`` as a type would find the member.
        args.insert(0, f"struct {safe_ident(sd.extends)} _f2c_parent")
    lines.append(f"    explicit {sd.name}(" + ", ".join(args) + ") {")
    if parent:
        lines.append(f"        {safe_ident(sd.extends)} = _f2c_parent;")
    for i, (m, _mval_i) in enumerate(params):
        # Assign ONLY a component the braced list actually supplied: an
        # omitted one is not "empty", it is not-to-be-touched — the
        # in-class initializer already gave it whatever the type declares, and
        # for an ALLOCATABLE component that is the UNALLOCATED state
        # (F2018 7.4.4.1).  See ``_OMITTED_TAG``.
        #
        # A native-descriptor ARRAY component takes `assign_component`, not
        # `operator=`: the structure constructor IS the component rule of
        # F2018 10.2.1.3 p2 (always deallocate, re-allocate with expr's
        # BOUNDS), while a whole allocatable variable only reallocates when
        # its extents differ and otherwise keeps its own bounds (p3).  The two
        # differ exactly when the extents conform and the bounds do not —
        # `x = struct_(ia(:))` with `x%ib` allocated -1:2 (measured:
        # gap_dg_alloc_comp_bounds_1's STOP 5) — and `operator=` states the
        # variable's rule.
        if isinstance(m.type, CppArrayType) and m.type.owning_descriptor:
            if m.is_allocatable:
                _assign = f"{safe_ident(m.name)}.assign_component(_f2c_v{i})"
            else:
                _assign = f"{safe_ident(m.name)}.bind_to(_f2c_v{i})"
        else:
            _assign = f"{safe_ident(m.name)} = _f2c_v{i}"
        _char_comp = (isinstance(m.type, CppStringType)
                      and getattr(m.type, 'component_storage', False))
        lines.append(f"        if constexpr (!std::is_same_v<_T{i}, "
                     + _OMITTED_TAG + ">) {")
        if _char_comp:
            from alforce.type_mapping import char_component_ref_type_name, \
                char_component_len_member_name
            _mn = safe_ident(m.name)
            _ln = char_component_len_member_name(_mn)
            # The adapter's assignment states the component rule; the length
            # argument is the static word under ifx, so the text is ABI-
            # agnostic.
            lines.append(
                f"            {char_component_ref_type_name()}"
                f"({_mn}, {_ln}) = _f2c_v{i};")
        else:
            lines.append(f"            {_assign};")
        lines.append("        }")
    lines.append("    }")


def _global_var_name(gv: CppGlobalVar) -> str:
    """C++ identifier for a global variable — module-mangled when parent set."""
    return DEFAULT_TARGET.global_var_symbol(gv.name, gv.module_name)


def _descriptor_element_name(arr_type: CppType) -> str:
    """The ELEMENT spelling of a native-descriptor array declaration.

    Delegates to ``abi.types.descriptor_element_name`` — the ONE authority
    the declaration renderer and the ABI's dummy binding also read — so the
    module symbol's ``extern``, its definition and the callee's parameter
    cannot name different element types.
    """
    from alforce.abi.types import descriptor_element_name
    return descriptor_element_name(arr_type)


def _module_var_type_text(t: CppType) -> str:
    """C++ spelling of a module-scope variable's type (the ABI authority's).

    A storage-association REFERENCE to a module variable must name the same
    type the variable is declared with, in the defining translation unit and
    in every using one — see ``abi.types.module_var_type_to_string``.
    """
    from alforce.abi.types import module_var_type_to_string
    return module_var_type_to_string(t)


def _reference_type_text(t: CppReferenceType) -> str:
    """``<module variable type>&`` — the type of a storage-association view."""
    ref_op = "&&" if t.is_rvalue else "&"
    return f"{_module_var_type_text(t.pointee_type)}{ref_op}"


def _preproc_depth_delta(directive: str) -> int:
    """Return net ``#if*``/``#endif`` nesting depth change for a directive string."""
    delta = 0
    for raw_line in directive.splitlines():
        line = raw_line.strip()
        if line.startswith(("#if ", "#if(", "#ifdef ", "#ifndef ")):
            delta += 1
        elif line.startswith("#endif"):
            delta -= 1
    return delta


def _common_scalar_layout(t: CppType) -> Optional[tuple[int, int]]:
    """Return ``(byte_size, natural_align)`` for a scalar C++ type, or None."""
    if isinstance(t, CppFundamentalType):
        return common_scalar_layout(t.name)
    if isinstance(t, CppStringType) and not t.deferred:
        s_len = str(t.length).strip()
        if s_len.isdigit() and int(s_len) > 0:
            return (int(s_len), 1)
    return None


def _emit_struct_common_block(
    sym: str,
    entries: List[tuple[str, str, int, CppType]],
    lines: List[str],
) -> bool:
    """Emit a ``struct _f2c_common_<sym>`` + anonymous-ns structured binding if contiguous."""
    if len(entries) < 2:
        return False
    ordered = sorted(entries, key=lambda item: item[2])
    cur_off = 0
    fields: List[tuple[str, str]] = []
    seen_names: set[str] = set()
    for alias, _rhs, off, pt in ordered:
        if off < 0 or alias in seen_names:
            return False
        layout = _common_scalar_layout(pt)
        if layout is None:
            return False
        sz, align = layout
        if off != cur_off or (off % align) != 0:
            return False
        seen_names.add(alias)
        fields.append((emit_type(pt), alias))
        cur_off += sz

    struct_name = f"_f2c_common_{sym}"
    lines.append(f"struct {struct_name} {{")
    # Group consecutive same-type fields (up to 8 per line) for readability.
    idx = 0
    while idx < len(fields):
        t_str = fields[idx][0]
        group: List[str] = []
        while idx < len(fields) and fields[idx][0] == t_str and len(group) < 8:
            group.append(fields[idx][1])
            idx += 1
        lines.append(f"    {t_str} {', '.join(group)};")
    lines.append("};")
    lines.append("namespace {")
    names = [alias for _t, alias in fields]
    if len(names) <= 8:
        lines.append(f"auto& [{', '.join(names)}] = *reinterpret_cast<{struct_name}*>(::{sym});")
    else:
        lines.append("auto& [")
        for start in range(0, len(names), 8):
            chunk = ", ".join(names[start:start + 8])
            sep = "," if start + 8 < len(names) else ""
            lines.append(f"    {chunk}{sep}")
        lines.append(f"] = *reinterpret_cast<{struct_name}*>(::{sym});")
    lines.append("}")
    return True


def _emit_header_module_namespaces(
    tu: CppTranslationUnit,
    lines: List[str],
) -> None:
    """Emit ``namespace f2c_mod::<mod>`` inline-reference aliases for module globals."""
    static_gv_names = {_global_var_name(g) for g in tu.global_vars if g.is_static and g.name}
    grouped: Dict[str, List[tuple[str, str, str, bool]]] = {}
    common_grouped: Dict[str, Dict[str, List[tuple[str, str, int, CppType]]]] = {}
    seen_per_ns: Dict[str, set[str]] = {}
    pp_depth = 0
    for gv in tu.global_vars:
        if gv.preproc_directive:
            pp_depth = max(0, pp_depth + _preproc_depth_delta(gv.preproc_directive))
            continue
        if pp_depth > 0 or not gv.module_name:
            continue
        if gv.is_static or gv.is_constexpr or gv.is_constexpr_def:
            continue
        if isinstance(gv.type, CppReferenceType) and gv.ref_init is None:
            continue
        if isinstance(gv.type, CppArrayType) and getattr(gv.type, "is_cray_pointee", False):
            continue
        if not gv.name:
            continue
        if isinstance(gv.type, CppReferenceType):
            assert gv.ref_init is not None
            rhs = gv.ref_init.render()
            if static_gv_names and any(
                re.search(rf"\b{re.escape(sname)}\b", rhs) for sname in static_gv_names
            ):
                continue
        else:
            rhs = _global_var_name(gv)
        safe_mod = safe_ident(gv.module_name.lower())
        ns = module_namespace_name(safe_mod)
        alias = safe_ident(gv.name.lower())
        seen = seen_per_ns.setdefault(ns, set())
        if alias in seen:
            continue
        seen.add(alias)
        if gv.is_common_view_only and isinstance(gv.type, CppReferenceType) and gv.common_block_sym:
            common_grouped.setdefault(ns, {}).setdefault(gv.common_block_sym, []).append(
                (alias, rhs, gv.common_byte_offset, gv.type.pointee_type)
            )
            grouped.setdefault(ns, [])
            continue
        grouped.setdefault(ns, []).append((safe_mod, alias, rhs, gv.is_ext_module_stub))

    for ns, entries in grouped.items():
        lines.append("")
        lines.append(f"namespace {ns} {{")
        for sym, cb_entries in common_grouped.get(ns, {}).items():
            if not _emit_struct_common_block(sym, cb_entries, lines):
                for alias, rhs, _off, _pt in cb_entries:
                    lines.append(f"inline auto& {alias} = {rhs};")
        for safe_mod, alias, rhs, is_ext_stub in entries:
            if is_ext_stub:
                guard = f"F2C_MOD_ALIAS_{safe_mod}_{alias}"
                lines.append(f"#ifndef {guard}")
                lines.append(f"#define {guard}")
                lines.append(f"inline auto& {alias} = {rhs};")
                lines.append("#endif")
            else:
                lines.append(f"inline auto& {alias} = {rhs};")
        lines.append(f"}} // namespace {ns}")


def _emit_header_global_vars(
    tu: CppTranslationUnit,
    lines: List[str],
    *,
    global_vars: Optional[List[CppGlobalVar]] = None,
) -> None:
    """Emit file-scope global variable declarations into the header."""
    for gv in (tu.global_vars if global_vars is None else global_vars):
        if gv.is_static and not gv.is_constexpr:
            continue
        if gv.preproc_directive:
            lines.append(gv.preproc_directive)
            continue
        if gv.is_constexpr_def:
            # A PARAMETER is DEFINED in the .cpp as a `constexpr` with internal
            # linkage; declaring it `extern` here would both conflict with that
            # definition and expose a name the linker cannot resolve.  The
            # definition is the single declaration.
            continue
        if gv.is_common_view_only:
            continue
        # A REFERENCE global is the module's storage-association VIEW (a
        # COMMON member or an EQUIVALENCE member): the storage lives in the
        # block/component object and this name is a reference bound to it.
        # Every using translation unit must declare it as a reference too —
        # a plain object declaration here would make the consumer read the
        # reference's own bytes as the variable's value.
        if isinstance(gv.type, CppReferenceType):
            lines.append(
                f"extern {_reference_type_text(gv.type)} "
                f"{_global_var_name(gv)};")
            continue
        if gv.is_constexpr:
            prefix = "constexpr "
        elif gv.is_extern:
            prefix = "extern "
        else:
            prefix = ""
        gv_type = gv.type
        # Module ALLOCATABLE (deferred-shape) array (module_name set → the
        # defining module provides the symbol): the linker symbol is a
        # compiler array descriptor — the Fortran ABI for ALLOCATABLE module
        # variables, whether the module is converted or stays native.  Declare
        # it as the descriptor view type so the mangled F2C_ABI_MODULE symbol
        # aliases the exact object the defining module provides.  This is the
        # single view for a module ALLOCATABLE array; the module's own header
        # and every using unit's extern declaration must match it
        # (gap_module_arr_decl_conflict).  Checked before the generic
        # extern+init branch: the module's own declaration carries a
        # definition-side init marker but must still render as a plain
        # descriptor extern (the definition lives in the module's .cpp).
        if (isinstance(gv_type, CppArrayType)
                and gv_type.is_assumed_shape
                and gv.module_name):
            from alforce.type_mapping import fortran_descriptor_type_name
            elem = _descriptor_element_name(gv_type)
            rank = len(gv_type.extents)
            lines.append(
                f"{prefix}{fortran_descriptor_type_name(elem, rank)} "
                f"{_global_var_name(gv)};")
            continue
        # Module deferred-length ALLOCATABLE CHARACTER (module_name set → the
        # defining module provides the symbol): the linker symbol is a
        # compiler-specific scalar descriptor — NOT a std::string — exactly
        # as a deferred-shape array's symbol is an array descriptor.  Declare
        # it as the descriptor view type so the mangled F2C_ABI_MODULE symbol
        # aliases the exact object the defining module provides, converted or
        # native (gap_module_char_mixed_dealloc).  Single view, mirroring the
        # array rule above.
        if (isinstance(gv_type, CppStringType) and gv_type.deferred
                and gv.module_name):
            from alforce.type_mapping import fortran_char_type_name
            lines.append(
                f"{prefix}{fortran_char_type_name()} "
                f"{DEFAULT_TARGET.char_len_module_symbol(gv.module_name, gv.name)};")
            continue
        # Module explicit-shape array (module_name set → the defining module
        # provides the symbol): its linker symbol is flat column-major data,
        # not an f2c::arr object — the Fortran ABI for an explicit-shape
        # module variable, whether the module is converted or stays native.
        # Declare it as a raw C array of the element type so the mangled
        # F2C_ABI_MODULE symbol resolves against the Fortran object byte-
        # identically.  This is the single view for a module explicit-shape
        # array; the module's own header and every using unit's extern
        # declaration must match it (gap_module_explicit_shape_arr_decl_conflict).
        # Checked before the generic extern+init branch: the module's own
        # declaration carries a definition-side init marker but must still
        # render as a plain flat-array extern (the definition lives in the
        # module's .cpp).  When every extent is an integer literal the flat
        # size is written statically; otherwise an extent is a symbol
        # (e.g. a PARAMETER in the native module), whose value this translation
        # unit does not know, so declare an array of unknown bound — the body
        # already references it through a flat `[]` subscript, which pointer
        # decay on the incomplete array type still satisfies.
        if isinstance(gv_type, CppArrayType) and gv_type.extents and gv.module_name:
            elem = emit_type(gv_type.element_type)
            _lbs = [str(b).strip() for b in (gv_type.lower_bounds or [])]
            # A CRAY POINTEE is an alias, not storage: the object must stay the
            # runtime container the ``set_ptr`` fixup binds to the pointer's
            # address, so neither the inline-storage form nor a raw C array
            # can carry it (measured: gap_dg_cray_pointers_5 — the Cray
            # pointer lives in a module, and the raw form left ``set_ptr`` no
            # member to call).
            if getattr(gv_type, 'is_cray_pointee', False):
                lines.append(f"{prefix}{emit_type(gv_type)} "
                             f"{_global_var_name(gv)};")
                continue
            # A DEFERRED-shape ALLOCATABLE/POINTER module array is the native
            # descriptor object (``owning_descriptor`` — the same declaration
            # a local one gets, set by DeclResolutionPass for both).  It has
            # no compile-time extent, so neither the ``farrs`` form (template
            # arguments must fold) nor the raw C array (``T name[0]``) can
            # carry it — and the raw form has no ``resize``/``deallocate``,
            # so the ALLOCATE statement in the module's own body did not even
            # compile.  ``emit_type`` already names the descriptor.
            if getattr(gv_type, 'owning_descriptor', False):
                lines.append(f"{prefix}{emit_type(gv_type)} "
                             f"{_global_var_name(gv)};")
                continue
            # A module explicit-shape array whose extents AND lower bounds are
            # all compile-time integers becomes an inline-storage
            # ``f2c::farrs``.  Its ONLY member is ``T _buf[N]``, so the
            # mangled symbol is still the flat column-major data a native
            # Fortran object defines (verified: a converted unit writing
            # through the declaration and a native gfortran unit reading it
            # agree element for element) — the ABI is untouched, and the body
            # gains the Fortran spelling ``stress({1,9})`` / ``stress(i)``
            # instead of ``f2c::raw_array_slice(stress, 1, 9, 1, 1)`` over a
            # bare pointer.  Every other shape keeps the raw C array: a
            # non-literal extent has no template argument to hold it, and the
            # unknown-bound form (``T x[]``) is not a compile-time shape at
            # all.
            if module_array_is_farrs(gv_type):
                from alforce.abi.names import farrs_type_name
                _spec = ", ".join(
                    [str(e).strip() for e in gv_type.extents]
                    + (_lbs if len(_lbs) == len(gv_type.extents)
                       else ["1"] * len(gv_type.extents)))
                lines.append(
                    f"{prefix}{farrs_type_name(elem, _spec)} "
                    f"{_global_var_name(gv)};")
            elif all(str(e).strip().isdigit() for e in gv_type.extents):
                size_expr = " * ".join(gv_type.extents)
                lines.append(
                    f"{prefix}{elem} {_global_var_name(gv)}[{size_expr}];")
            else:
                lines.append(f"{prefix}{elem} {_global_var_name(gv)}[];")
            continue
        # Extern+init → extern declaration only (definition lives in .cpp).
        if gv.is_extern and gv.init:
            lines.append(f"{prefix}{emit_type(gv.type)} {_global_var_name(gv)};")
            continue
        if isinstance(gv_type, CppArrayType) and gv_type.extents:
            dim_args = ", ".join(gv_type.extents)
            if gv.init and gv.init != "{0}":
                if gv.init.startswith('{'):
                    # Same syntax as _emit_global_var: 1-D arr uses its
                    # initializer-list ctor, multi-dim arr the
                    # dims+initializer-list ctor.
                    if len(gv_type.extents) == 1:
                        init = f" = {gv.init}"
                    else:
                        init = (
                            f"(std::array<int, {len(gv_type.extents)}>"
                            f"{{{dim_args}}}, {gv.init})")
                elif len(gv_type.extents) == 1:
                    init = f"({dim_args}, {gv.init})"
                elif _is_scalar_fill_init(gv.init):
                    # Scalar fill on a rank>=2 array: the dims+value
                    # constructor (see ``_emit_var_decl``).
                    init = (
                        f"(std::array<int, {len(gv_type.extents)}>"
                        f"{{{dim_args}}}, {gv.init})")
                else:
                    init = f" = {gv.init}"
            else:
                init = f"({dim_args})"
        else:
            init = f" = {gv.init}" if gv.init else ""
        lines.append(f"{prefix}{emit_type(gv.type)} {_global_var_name(gv)}{init};")


def emit_common_blocks_header(common_blocks: list) -> str:
    """Emit common_blocks.h.

    Provides the COMMON block storage as common symbols
    (``__attribute__((common))``) — the ELF equivalent of Fortran's
    ``.comm``: the linker merges the storage contributed by every
    translation unit that declares the block into a single allocation
    (largest size wins), so .bss does NOT accumulate per converted unit
    (weak definitions, by contrast, are kept one-per-TU by GNU ld and
    eventually overflow the 2^31 PC32 range).  Each generated .cpp
    includes this header and therefore stays self-linkable, matching
    Fortran, where any unit declaring a COMMON block provides its
    storage.  Strong definitions (common_blocks.cpp) and Fortran BLOCK
    DATA symbols take precedence over common symbols.
    """
    shim = (
        "// Compiler-attribute shims: alforce targets GCC/Clang (ELF); "
        "non-GNU compilers degrade to plain definitions.\n"
        "#if defined(__GNUC__) || defined(__clang__)\n"
        "#define F2C_ATTR_COMMON __attribute__((common))\n"
        "#define F2C_ATTR_WEAK __attribute__((weak))\n"
        "#else\n"
        "#define F2C_ATTR_COMMON\n"
        "#define F2C_ATTR_WEAK\n"
        "#endif\n"
    )
    lines = ["// Generated by alforce -- COMMON block common-symbol storage",
             "#pragma once",
             '#include <cstdint>',
             shim,
             "",
             'extern "C" {']
    for cb in common_blocks:
        sym = cb.cpp_name
        sz = cb.size or 8
        # A block whose storage symbol is also a PROCEDURE symbol in this
        # project cannot be declared in a TU that defines that procedure: one
        # translation unit cannot hold two entities with one linker name, and
        # the C++ declaration alone already conflicts ("redeclared as
        # different kind of entity").  NASTRAN-95 has `SUBROUTINE DRWAXS`
        # (mds/nastplot.f) and `COMMON /DRWAXS/` (bd/plotbd.f and others) —
        # legal Fortran, which keeps the two namespaces apart, and never a
        # problem for gfortran because it never puts both in one TU.
        #
        # The guard lets such a TU opt out (see CppUnit.common_skip) while
        # every other TU keeps the declaration.  Fortran's `SUBROUTINE DRWAXS`
        # does not declare that COMMON, so opting out costs it nothing.
        lines.append(f"#ifndef F2C_SKIP_COMMON_{sym}")
        lines.append(f"    // COMMON /{cb.name}/ ({sz} bytes)")
        lines.append(f"    F2C_ATTR_COMMON char {sym}[{sz}];")
        lines.append("#endif")
    lines.append("} // extern \"C\"")
    return "\n".join(lines)


def emit_common_blocks_source(common_blocks: List[CppCommonBlock],
                              bd_blocks: Optional[Set[str]] = None,
                              constructors: Optional[List[CppFunction]] = None) -> str:
    """Emit common_blocks.cpp.

    common_blocks.cpp provides the primary (strong) definition for each COMMON
    block so it takes precedence over both Fortran common symbols and the
    common-symbol definitions in common_blocks.h.  BD-initialized blocks use
    weak so Fortran BLOCK DATA can override.

    Does not include common_blocks.h: that header now contains the
    common-symbol storage definitions, and re-defining the same symbols
    strongly in this translation unit would be a redefinition error.

    *constructors* (CppFunction with ``is_constructor=True``) hold the BLOCK
    DATA initializers — they live here, not in every per-file .cpp.
    """
    if bd_blocks is None:
        bd_blocks = set()
    shim = (
        "// Compiler-attribute shims: alforce targets GCC/Clang (ELF); "
        "non-GNU compilers degrade to plain definitions.\n"
        "#if defined(__GNUC__) || defined(__clang__)\n"
        "#define F2C_ATTR_COMMON __attribute__((common))\n"
        "#define F2C_ATTR_WEAK __attribute__((weak))\n"
        "#else\n"
        "#define F2C_ATTR_COMMON\n"
        "#define F2C_ATTR_WEAK\n"
        "#endif\n"
    )
    lines = ['// Generated by alforce -- COMMON block definitions',
             shim,
             "",
             'extern "C" {']
    for cb in common_blocks:
        sym = cb.cpp_name
        sz = cb.size or 8
        lines.append(f"    // COMMON /{cb.name}/ ({sz} bytes)")
        weak = " F2C_ATTR_WEAK" if cb.name in bd_blocks else ""
        # alignas(32) matches/exceeds the alignment Fortran compilers request
        # for a COMMON symbol (gfortran 16, ifort 32).  Without it, the strong
        # C++ definition's lower alignment makes ld warn ("alignment ... smaller
        # than ...") when the same block is also defined by Fortran objects in
        # a mixed build.  Over-aligning the base never changes member offsets.
        lines.append(f"    alignas(32) char {sym}[{sz}]{weak};")
    lines.append("} // extern \"C\"")
    for cf in constructors or []:
        lines.append("")
        lines.append('extern "C" {')
        _emit_function(cf, lines, 0)
        lines.append("} // extern \"C\"")
    return "\n".join(lines)


# ── Translation unit emission ───────────────────────────────────

