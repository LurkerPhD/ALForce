"""
C++ IR AST nodes.

This module defines the intermediate representation between the
Fortran→C++ transformer and the C++ emitter.  Each node represents
a C++ language construct that can appear in the generated output.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Iterator, List, Optional, Any, Tuple, Union, TYPE_CHECKING
if TYPE_CHECKING:
    from alforce.cpp_ir.expressions import CppExpression
from alforce.cpp_ir.cpp_types import CppType, CppFundamentalType
from alforce.abi.names import F2C_INTEGER_CTOR


# ═══════════════════════════════════════════════════════════════════
# Top-level
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppStructDef:
    """A C++ struct definition for a Fortran derived type."""
    name: str = ""
    members: List['CppStructMember'] = field(default_factory=list)
    comment: str = ""
    # Type-bound procedure bindings of the Fortran derived type, as
    # ``CppStructBinding`` entries.  They are NOT C++ fields (a binding is a
    # procedure, not storage), but they belong to the same declaration
    # authority as ``members``: a call ``obj%name(...)`` resolves ``name``
    # through the declared type, so the table travels with the struct.
    bindings: List['CppStructBinding'] = field(default_factory=list)
    # FINAL procedure names declared by the Fortran type (``final :: s1, s2``,
    # F2018 R454), lowercased, in declaration order.  Like the bindings they
    # are not C++ fields but they belong to the same declaration authority:
    # finalization invokes them for an object of this type, so the call sites
    # resolve them through the declared type — never through a name-keyed
    # side table (``src/hir/finalize.py`` is the one fold).
    finals: List[str] = field(default_factory=list)
    # The FIRST final that applies ELEMENT BY ELEMENT — a scalar dummy or an
    # ELEMENTAL one (F2018 7.5.3.2) — as its emitted ABI symbol, or "" when
    # the type declares none of that shape.  Decided in LOWERING, where the
    # callee signatures that answer rank/elemental live (``final_hir``'s
    # ``_proc_rank``/``_proc_is_elemental``), and carried here so the emitter
    # can state the runtime's dynamic-type finalizer without a symbol-table
    # lookup of its own.  A rank-N final is deliberately NOT recorded: the
    # dynamic-type walk finalizes one element at a time, and a whole-array
    # descriptor cannot be built from a per-element walk.
    scalar_final: str = ""
    # The defining module of ``scalar_final``, for ABI mangling; "" when the
    # final is not module-contained.
    scalar_final_module: str = ""
    # The finals that take the WHOLE ARRAY — one per RANK the type declares
    # (F2018 7.5.6.2(1)(1): rank match comes before the elemental fallback,
    # and a type may declare one final per rank).  Recorded beside
    # ``scalar_final`` for the same reason: the dynamic-type finalizer must
    # select the same subroutine the declared-type path would, and only the
    # declaration says which that is.  ``(emitted ABI symbol, rank)``;
    # empty when the type declares no array-shaped final.
    array_finals: List['tuple'] = field(default_factory=list)
    array_finals_module: str = ""
    # EXTENDS(parent): the C++ struct name of the parent type, empty when the
    # Fortran type is not an extension.  The emitter spells the containment
    # the standard defines (F2018 7.5.1): a child object CONTAINS the parent
    # component, so the emitted struct holds it under ``parent`` — the name a
    # part reference to an inherited component resolves through.
    extends: str = ""
    #: True when the EXTENDS parent is an EMPTY class — zero-width as a
    #: subobject.  C++ gives any data member at least one byte, which would
    #: shift every member after the parent; the emitter puts
    #: ``F2C_NO_UNIQUE_ADDRESS`` on the member so it occupies no storage
    #: (measured: gap_empty_abstract_parent_layout).
    extends_zero_sized: bool = False
    #: The module whose scoping unit declares the type, lowercased; empty for
    #: a type declared outside a module.  A type-bound binding's target is a
    #: module procedure of THAT module (F2018 C774), so the spelling a
    #: ``o%name(...)`` call reaches is decided from here — not from the flat
    #: name-keyed owner map, which holds one owner per bare name.
    module: str = ""
    #: Original lowercased Fortran derived-type name before C++ identifier
    #: escaping (``safe_ident`` / ``derived_type_name``), needed for native
    #: compiler vtab/dyntype symbol naming.
    fortran_name: str = ""
    #: gfortran's procedure-pointer component order for this type's bindings,
    #: as recorded in the reference compiler's module artifact at conversion
    #: time.  The runtime's synthetic gfortran vtable lays its slots out in
    #: this order; empty means the reference order was not available and the
    #: runtime falls back to parent-vtable address matching.
    gfortran_vtab_order: List[str] = field(default_factory=list)
    #: True when this struct definition is a stub copied from an unconverted
    #: external module (.mod). Multiple consumer headers can carry the same
    #: stub, so the emitter wraps both the definition and its poly_* trait
    #: specializations in per-type include guards.
    is_ext_module_stub: bool = False
    #: True when the Fortran derived type carries the SEQUENCE attribute
    #: (F2018 7.5.2.4): identical-layout SEQUENCE types in different scoping
    #: units are storage-associated and may alias across void* call boundaries.
    is_sequence: bool = False


@dataclass
class CppStructBinding:
    """A derived type's type-bound procedure binding.

    ``name`` is the binding name written after ``%``; ``target`` the
    procedure it dispatches to; ``nopass`` True when the binding is declared
    NOPASS (so no passed-object argument is injected).  A binding declared as
    an OPERATOR keeps the operator's own spelling as its ``name``.

    ``pass_arg`` is the ``PASS(arg-name)`` spec's dummy name (F2018 R447):
    WHICH dummy of the target is the passed object, empty when the spec was
    omitted — the target's FIRST dummy is then the default.  It is the single
    authority for that position (``hir.call_args.passed_object_dummy``), read
    by every layer that drops, offsets or inserts the passed-object slot.

    A GENERIC binding (``GENERIC :: name => s1, s2``) names no single
    procedure, so its ``target`` is empty and ``generics`` holds the specific
    binding names in declaration order (F2018 R751).  Which of them a
    reference dispatches to is decided by the actual arguments, in the
    resolution layer — this node only carries the declaration.  A generic
    carries no pass-arg-spec of its own (F2018 R450): each specific binding
    carries its own.
    """
    name: str = ""
    target: str = ""
    nopass: bool = False
    pass_arg: str = ""
    generics: List[str] = field(default_factory=list)
    #: The interface-name from ``procedure (iface-name) :: binding`` (R446),
    #: carried as plain data from the HIR declaration.  A DEFERRED binding
    #: binds to no procedure of this code, so this name is the only route to
    #: its result type (the interface statement is that procedure's
    #: declaration, F2018 15.4.3.2).
    iface: str = ""
    #: ``DEFERRED`` (R446): the binding names an INTERFACE, not a procedure
    #: of this code, so it has no callable target (see
    #: ``hir.bindings.defined_io_specific``).
    deferred: bool = False
    #: ``NON_OVERRIDABLE`` (R446): an extension may not override this binding,
    #: so a reference through it always reaches ``target`` and needs no
    #: run-time lookup.  It is the one attribute that suppresses the dispatch
    #: F2018 15.5.2.4 otherwise requires of a polymorphic object.
    non_overridable: bool = False
    #: The module whose mangled symbol ``target`` lives at, decided by
    #: ``hir.proc_owner.module_proc_owner`` in the pass that builds the struct
    #: — ``""`` when the target is a TOP-LEVEL external procedure.
    #:
    #: It is NOT the struct's own module.  F2018 C774 lets a ``procedure``
    #: binding name either a module procedure of the declaring module OR an
    #: external procedure with an explicit interface — and for the second the
    #: module owns no symbol at all; the definition (if any) is elsewhere and
    #: the address is the bare ``F2C_ABI_PROC(name)``.  Assuming the struct's
    #: module for both emitted ``&F2C_ABI_MODULE(mod, proc)`` for a procedure
    #: the module never defines (measured: gap_dg_whole_file_27, whose
    #: ``base_allocate_mnnz`` is declared in an INTERFACE block only —
    #: ``'__base_mat_mod_MOD_base_allocate_mnnz' was not declared in this
    #: scope``).  Carried as data for the same reason ``scalar_final_module``
    #: is: the emitter states the answer, it does not look one up.
    target_module: str = ""
    target_abi_symbol: str = ""
    guarded_arms: Optional[List[Tuple[str, List['CppStructBinding']]]] = None


@dataclass
class CppStructMember:
    """A single field in a C++ struct.

    ``name`` is the lower-case **Fortran** component name — the key every
    derived-type metadata table is built and queried with
    (``ctx.struct_members`` / ``ctx.struct_proc_components`` /
    ``struct_ctor``'s component binding, all read with the name a source
    reference carries).  The C++ FIELD spelling is produced where the C++
    text is produced, by the ONE name mangler (``abi.safe_ident``): the
    definition in ``emitter._emit_struct_defs`` and every use in
    ``lowering.expr_hir``/``lowering.stmt_hir`` escape through it, so a
    Fortran component named ``int`` declares and references the same field
    (``int_``) instead of emitting a struct that does not compile
    (compiler invariant 4).  Keeping the Fortran name here is what stops the
    two spellings from drifting apart in the tables that answer "which
    component does this ``%name`` mean".
    """
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType(F2C_INTEGER_CTOR, 4))
    array_extents: List[str] = field(default_factory=list)  # e.g. ["3"] or ["2", "3"]
    init: Optional[str] = None
    # Default initializer whose SPELLING the C++ emitter owns, as a typed
    # node — the procedure designator a procedure-pointer component defaults
    # to (``reinterpret_cast<void*>(&F2C_ABI_MODULE(mod, proc))``).
    # Same split as ``CppVarDecl.init`` / ``CppVarDecl.init_expr``: ``init``
    # holds a pre-rendered string (literals), ``init_expr`` a node the
    # emitter renders.  At most one of the two is set.
    init_expr: Optional['CppExpression'] = None
    # True when ``init`` / ``init_expr`` on an array component is a SCALAR
    # broadcast initializer (F2018 7.5.4.6 / 10.2.1.3), matching
    # ``CppVarDecl.init_is_scalar_fill``.  The emitter fills every element via
    # ``farrs::filled(v)`` (or ``arr``'s fill constructor) instead of expanding
    # an O(N) element list.
    init_is_scalar_fill: bool = False
    # (owning module, Fortran procedure name) of a procedure-pointer
    # component's default initializer (``procedure(iface), pointer :: p =>
    # proc``).  Metadata for the header-include resolver
    # (``lower_to_cppir._proc_init_header_includes``): a header whose struct
    # such an initializer must be able to NAME that procedure's ABI symbol,
    # which for a procedure of another converted module means including that
    # module's header.  Not part of the rendering (``init_expr`` is that).
    proc_init: Optional[Tuple[str, str]] = None
    # True for a procedure-POINTER component (F2018 R741) — the ``void*``
    # member whose value is a code address.  False for every ordinary data
    # member, including the plain ``void*`` a Cray pointer or ``TYPE(c_ptr)``
    # produces: only a proc-component's value can be CALLED, and a call
    # through it injects the object unless the declaration says NOPASS.
    is_proc_component: bool = False
    is_allocatable: bool = False
    # True for a scalar value member whose type is an EMPTY class.  The
    # emitter marks it ``F2C_NO_UNIQUE_ADDRESS`` so it stays zero-width
    # instead of adding the one byte C++ gives any member (see
    # ``CppStructDef.extends_zero_sized``).
    is_zero_sized: bool = False
    # The component's own ``NOPASS`` spec (F2018 R742).  Absent it, the
    # interface's first dummy is the passed-object dummy, so a call through
    # the component passes the object as its first actual argument.
    nopass: bool = False
    # The component's ``PASS(arg-name)`` spec (F2018 R742): WHICH interface
    # dummy receives the object.  Empty means the first — the same rule a
    # type-bound binding follows (``hir.call_args.passed_object_dummy``).
    pass_arg: str = ""
    # The interface the component is declared with (``PROCEDURE(iface)``).
    # The component's declaration IS a callee declaration: a call through the
    # component reads each dummy's attributes — descriptor vs target, and
    # whether a hidden CHARACTER length follows — from this interface.
    proc_iface: str = ""
    # Optional preprocessor-guarded variants for a component whose type/shape
    # depends on compile-time CPP conditions (e.g. ``real(RK)``).
    guarded_arms: Optional[List[Tuple[str, List['CppStructMember']]]] = None


@dataclass
class CppTranslationUnit:
    """A single ``.cpp`` file."""
    source_path: str = ""                # original .f path (for header comment)
    header_name: str = ""                # corresponding .h file basename
    header_guard_path: str = ""          # relative path for unique include guard
    includes: List[str] = field(default_factory=list)
    cpp_includes: List[str] = field(default_factory=list)  # headers used only by this .cpp
    extern_c_blocks: List[CppExternBlock] = field(default_factory=list)
    global_vars: List[CppGlobalVar] = field(default_factory=list)
    common_blocks: List[CppCommonBlock] = field(default_factory=list)
    forward_decls: List[str] = field(default_factory=list)  # extern "C" { void f_(); }
    cpp_forward_decls: List[str] = field(default_factory=list)
    constructor_functions: List[CppFunction] = field(default_factory=list)
    struct_defs: List[CppStructDef] = field(default_factory=list)  # derived type definitions for header


@dataclass
class CppExternBlock:
    """``extern \"C\" { ... }`` block containing ABI-compatible functions."""
    functions: List[CppFunction] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# Functions
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppPreprocessorFunctionArm:
    directive: str = ""
    function: Optional['CppFunction'] = None


@dataclass
class CppFunction:
    """A generated ``extern \"C\"`` function (Fortran subroutine/function)."""
    name: str = ""
    return_type: CppType = field(default_factory=lambda: CppFundamentalType("void", 0))
    params: List[CppParam] = field(default_factory=list)
    body: List[CppStatement] = field(default_factory=list)
    early_decls: List[CppStatement] = field(default_factory=list)  # emitted BEFORE void* dereference
    is_program: bool = False             # True for PROGRAM units (main)
    comment: str = ""                    # Fortran source signature for annotation
    is_constructor: bool = False         # True for BlockData __attribute__((constructor))
    module_name: str = ""                # parent module name for ABI mangling (F2C_ABI_MODULE)
    is_bind_c: bool = False              # BIND(C): emit bare C name (no module prefix / underscore)
    #: The Fortran unit this function was lowered from, as its scope identity
    #: ``(file_id, unit_name)``.  A CppIR post-pass that needs the unit's OWN
    #: declaration scope (Cray pointee extents, for one) must not re-derive it
    #: from the function name: a name denotes every unit that carries it, and
    #: two subroutines of one file may both declare ``dpte1``.  Empty when a
    #: producer did not record it.
    source_file: str = ""
    source_unit: str = ""
    guarded_return_type: Optional['CppParam'] = None
    guard_arms: List[CppPreprocessorFunctionArm] = field(default_factory=list)
    guard_end_directive: str = "#endif"
    is_static_helper: bool = False       # file-scope static helper (e.g. ENTRY _impl)
    is_internal_linkage: bool = False    # TU-private module procedure (static with ABI symbol name)
    skip_void_deref: bool = False        # thin forwarding stub: skip expand_void_params()
    #: Function-level declarative OpenMP pragmas (e.g. ``declare simd``) that
    #: must immediately precede the function declaration and definition.
    omp_directives: List['CppOmpDirective'] = field(default_factory=list)


def cpp_function_leaves(func: CppFunction) -> Iterator[CppFunction]:
    """Visit definitions in mutually exclusive function alternatives."""
    if not func.guard_arms:
        yield func
    else:
        for arm in func.guard_arms:
            if arm.function is not None:
                yield from cpp_function_leaves(arm.function)


@dataclass
class CppPreprocessorParamArm:
    directive: str = ""
    param: Optional['CppParam'] = None


@dataclass
class CppParam:
    """A function parameter (always ``void*`` for ABI, with typed alias)."""
    name: str = ""
    cpp_name: str = ""                   # resolved C++ variable name (handles intrinsic collisions)
    type: CppType = field(default_factory=lambda: CppFundamentalType("void", 0))
    is_void_ptr: bool = True             # wrapped in void* for ABI
    is_assumed_char: bool = False        # character*(*): needs hidden length + fstring_view
    is_optional: bool = False            # OPTIONAL attribute (may be nullptr)
    is_const: bool = False               # INTENT(IN): typed alias is `const T&`
    # ALLOCATABLE attribute on this dummy.  A declared ATTRIBUTE, not a shape,
    # like the two above — and it is what tells the ABI binder that the dummy
    # is a MUTABLE object of the caller (ALLOCATE / DEALLOCATE / ALLOCATED are
    # legal on it), so its slot must be bound as the caller's own array rather
    # than a read-only view.  The single reader is
    # ``abi.calling._emit_assumed_char_derefs``.
    is_allocatable: bool = False
    # A CHARACTER dummy whose DECLARED length is a specification expression
    # over other dummies (``CHARACTER(LEN=LEN(S)-20) :: t``) carries that
    # length here, already rendered in the CALLEE's scope.  Fortran fixes a
    # dummy's length to its DECLARATION (F2018 8.5.8.1), so the prologue
    # binds the view from this value rather than from the ABI's hidden
    # length slot — the slot carries the ACTUAL's length, which the
    # declaration may deliberately differ from (measured:
    # gap_dg_char_result_1's ``f2``, whose result length is 110 for arguments
    # of length 80 and 60, not 120).
    assumed_char_len_expr: str = ""
    # INTENT(OUT) on an ALLOCATABLE dummy: F2018 8.5.10.2 makes the dummy
    # (and hence the caller's actual, F2018 15.5.2.4) DEALLOCATED on entry.
    # The prologue states it once, where the dummy is bound.
    is_intent_out: bool = False
    # INTENT(OUT) on a derived-type dummy whose type DECLARES a default
    # initializer: F2018 8.5.10 makes the dummy's components undefined on
    # entry "except that any component that has default initialization
    # becomes defined with its default initialization", and the prologue
    # applies that default to the CALLER's object (15.5.2.4).  Decided by
    # ``abi.calling.resets_default_init`` — the declaration layer that holds
    # the type table — so the emitter spells a statement, never a rule.
    resets_default_init: bool = False
    is_value: bool = False               # BIND(C) VALUE: passed by value (not void*)
    # Fortran VALUE attribute on a NON-BIND(C) dummy.  Such a dummy is a copy
    # of the actual (F2018 8.5.9: no association with it, so a definition in
    # the body is not visible to the caller) and it is a widely used
    # extension outside BIND(C).  The ABI stays ``void*`` — a mixed build's
    # native callers pass the address either way — so the copy is made in the
    # prologue, where every other dummy is bound.  Kept separate from
    # ``is_value`` because that flag also selects the BY-VALUE SIGNATURE,
    # which is a BIND(C)-only boundary.
    is_value_copy: bool = False
    is_bind_c_byaddr: bool = False       # BIND(C) non-VALUE: deref uses the raw pointer name
    # BIND(C) non-VALUE: the C type at the boundary — the POINTEE the emitter
    # appends `*` to.  Filled by the ABI layer (lowering.unit_hir /
    # entry_hir) from ``type_mapping.bind_c_interop_element_type``, so an
    # array dummy is a pointer to its ELEMENT and a `character(kind=c_char)`
    # is `char`.  ``None`` = the Fortran view type ``type`` is the boundary
    # type (not a BIND(C) by-address param, or a non-interoperable shape).
    bind_c_abi_type: Optional[CppType] = None
    default_value: Optional[str] = None  # default value in function signature
    # ``PROCEDURE(iface), POINTER :: p`` — a procedure-POINTER dummy.  Its
    # slot holds the ADDRESS of the caller's pointer object (the reference
    # compiler passes ``T (**p)()``), so the prologue binds a ``void*&``
    # reference to it: an association in the body (``p => abs``) then defines
    # the caller's pointer, as F2018 15.5.2.4 requires.  See
    # ``abi.calling._emit_proc_pointer_binding``.
    is_proc_pointer: bool = False
    is_entry_nullable: bool = False      # ENTRY union param: may be nullptr when absent from entry
    alloc_char_len_name: Optional[str] = None
    alloc_char_dummy_len_name: Optional[str] = None
    guard_arms: List[CppPreprocessorParamArm] = field(default_factory=list)
    guard_end_directive: str = "#endif"


# ═══════════════════════════════════════════════════════════════════
# Statements (base)
# ═══════════════════════════════════════════════════════════════════

class CppStatement:
    """Base class for all C++ statements.

    Provides ``to_dict()`` / ``from_dict()`` for uniform serialization
    across the entire CppIR node hierarchy (see architecture audit M-4).
    """
    source_loc: Any = None  # SourceLocation of the originating Fortran stmt

    def to_dict(self) -> dict:
        """Recursively serialize this node and its children to a plain dict.

        The dict contains ``__type__`` set to the class name, plus all
        dataclass fields recursively converted.  Circular references
        are NOT handled — CppIR trees are acyclic by construction.
        """
        return _dataclass_to_dict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'CppStatement':
        """Reconstruct a CppStatement from a dict produced by ``to_dict()``.

        The ``__type__`` key is used to dispatch to the correct subclass.
        """
        return _dataclass_from_dict(data)


@dataclass
class CppCompound(CppStatement):
    """A brace-enclosed block ``{ ... }``."""
    stmts: List[CppStatement] = field(default_factory=list)


CppGuardExpr = Tuple[Any, ...]


@dataclass
class CppPreprocessorArm:
    directive: str = ""
    body: List[CppStatement] = field(default_factory=list)
    condition: Optional[CppGuardExpr] = None


@dataclass
class CppPreprocessorChoice(CppStatement):
    arms: List[CppPreprocessorArm] = field(default_factory=list)
    end_directive: str = "#endif"


@dataclass
class CppVarDecl(CppStatement):
    """A variable declaration (with optional initializer).

    ``init_expr`` is the canonical initializer — a typed ``CppExpression``.
    ``init`` (raw string) is auto-converted to ``CppLiteral`` in ``__post_init__``
    for backward compatibility (architecture audit M-1b).
    """
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType(F2C_INTEGER_CTOR, 4))
    init: Optional[str] = None           # raw string (auto-converted to init_expr)
    init_expr: Optional['CppExpression'] = None  # canonical typed initializer
    init_direct: bool = False           # direct construction from initializer arguments
    is_static: bool = False
    is_const: bool = False
    is_constexpr: bool = False
    is_extern: bool = False
    alignas: str = ""                    # alignment specifier, e.g. "16" → `alignas(16)`
    comment: str = ""                    # Fortran variable name for annotation
    lead_comment: str = ""               # standalone comment line emitted before the decl
    #: This declaration DELIBERATELY redeclares an outer name in an inner
    #: scope, and C++ block scope is what makes it correct: a SELECT TYPE
    #: branch binds its associate name to a guard-typed view of the
    #: polymorphic selector (F2018 11.1.3), shadowing the descriptor.  The
    #: duplicate-declaration fold (``transform.dedup_cpp_var_decls``, which
    #: exists because Fortran has no block scoping) must therefore KEEP it.
    is_shadow: bool = False
    #: The INITIALIZER is a SCALAR value being broadcast over the array's
    #: elements (``real :: G(1,nState) = ZERO``), not an array value being
    #: stored into it (``= RESHAPE(...)``).  The initializer's own Fortran
    #: type decides this, at the lowering site that has it; the emitter
    #: cannot, because a bare name (``zero``) and a whole-array variable
    #: (``b``) are spelled identically.
    init_is_scalar_fill: bool = False
    common_block_sym: str = ""
    common_byte_offset: int = -1

    def __post_init__(self) -> None:
        # Auto-convert legacy string init to CppLiteral init_expr
        if self.init is not None and self.init_expr is None:
            from alforce.cpp_ir.expressions import CppLiteral
            self.init_expr = CppLiteral(value=self.init)
            self.init = None  # clear legacy field to avoid confusion


@dataclass
class CppExprStmt(CppStatement):
    """An expression statement (e.g. ``a = b + c;``).

    ``expr_obj`` is a typed ``CppExpression`` node rendered to C++ text.
    """
    expr_obj: 'CppExpression' = None  # type: ignore[assignment]
    # PROVENANCE, not shape: this statement was emitted from the same
    # declaration that already carries the value it assigns (see
    # ``_decl_append_init``), so it re-applies the declared initial value by
    # construction.  It is dead the moment the declaration survives with that
    # initializer — a fact no rendering of the two can establish, because the
    # declaration's initializer is rendered in an INITIALIZER context and the
    # statement's right-hand side in a VALUE context (an array constructor is
    # ``{1, 2, 3}`` in one and ``f2c::array<T, 1>({1, 2, 3})`` in the other).
    is_decl_init: bool = False

    def __post_init__(self) -> None:
        from alforce.cpp_ir.expressions import CppLiteral
        if self.expr_obj is None:
            self.expr_obj = CppLiteral(value="")
        elif isinstance(self.expr_obj, str):
            self.expr_obj = CppLiteral(value=self.expr_obj)


@dataclass
class CppUsingStmt(CppStatement):
    """A C++ ``using`` directive or declaration inside a block.

    When ``names`` is empty, emits ``using namespace <namespace>;``.
    When ``names`` is non-empty, emits ``using <namespace>::n1, <namespace>::n2;``.
    """
    namespace: str = ""
    names: tuple[str, ...] = ()


@dataclass
class CppPreprocDirective(CppStatement):
    """A C preprocessor directive line inherited verbatim into the C++.

    ``text`` is the full directive (e.g. ``#ifdef F2C_TEST_MACRO``, ``#else``,
    ``#endif``).  The emitter prints it at its statement position so the C++
    compiler performs the same conditional branch cut as the Fortran build.
    """
    text: str = ""


@dataclass(frozen=True)
class CppOmpArrayReduction:
    """One array variable an OpenMP reduction clause is lowered for.

    C/C++ OpenMP's predefined reduction identifiers accept only scalars and
    raw pointer sections, while every generated Fortran array is a class type.
    A whole-array reduction is therefore lowered to an array-section reduction
    over a contiguous pack of the array's elements, with the array name
    shadowed inside the construct by a view over that pack and unpacked back
    afterwards.  ``source_name`` is the clause item's Fortran spelling (the
    token the pragma text carries); ``var_name`` is the emitted C++ variable
    the view shadows and the unpack writes into; ``prefix`` names the
    generated temporaries (``<prefix>_proto``, ``<prefix>_buf``,
    ``<prefix>_p``, ``<prefix>_len``).
    """
    source_name: str = ""
    var_name: str = ""
    prefix: str = ""


@dataclass(frozen=True)
class CppOmpPrivateArray:
    """One allocatable array named in an OpenMP ``private(...)`` clause.

    Fortran's private clause creates a new list item per implicit task; for
    an ALLOCATABLE list item allocated on entry the new item gets the same
    bounds, unallocated on entry it stays unallocated.  Lowering turns the
    item into a ``firstprivate`` helper whose per-thread copy allocates that
    storage and destroys it with the implicit task, and binds the Fortran
    name to the copy inside the construct.  ``var_name`` is the emitted C++
    variable; ``prefix`` names the helper; ``type_name`` is the helper's
    rendered C++ type.
    """
    source_name: str = ""
    var_name: str = ""
    prefix: str = ""
    type_name: str = ""


@dataclass(frozen=True)
class CppOmpReductionClause:
    """One structured OpenMP reduction clause.

    Covers ``reduction``, ``task_reduction``, and ``in_reduction`` clauses with
    their C/C++ reduction identifier, optional modifier (e.g. ``inscan``), and
    list items.
    """
    kind: str = "reduction"
    modifier: str = ""
    operator: str = "+"
    items: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CppOmpClauseSet:
    """Structured representation of an OpenMP directive's construct and clauses.

    ``construct`` holds the leading C/C++ construct words (preserving attached
    names such as ``critical(my_crit)``).  ``extra_clauses`` retains every
    unmigrated clause verbatim so nothing is silently dropped.  ``order``
    records ``(slot, index)`` pairs from the source directive so rendering
    preserves original clause ordering.  ``unclassified_refs`` records free
    references in a ``default(none)`` region that are not covered by explicit,
    predetermined, region-local, or compiler-synthesized rules.
    """
    construct: str = ""
    default: Optional[str] = None
    shared: Tuple[str, ...] = ()
    private: Tuple[str, ...] = ()
    firstprivate: Tuple[str, ...] = ()
    lastprivate: Tuple[str, ...] = ()
    reductions: Tuple[CppOmpReductionClause, ...] = ()
    extra_clauses: Tuple[str, ...] = ()
    order: Tuple[Tuple[str, int], ...] = ()
    unclassified_refs: Tuple[str, ...] = ()


@dataclass
class CppOmpDirective(CppStatement):
    """An OpenMP pragma, at its statement position.

    ``clauses`` carries the structured construct/clause model rendered by
    ``cpp_ir._emit_stmts.render_omp_clauses``; ``payload`` keeps the rendered
    C pragma text for backward compatibility and for directly constructed
    directives whose ``clauses`` is ``None``.

    ``mapped`` is False when the Fortran directive's name is not one the
    mapping table recognises: the pragma is still emitted (dropping it would
    delete a requirement the source stated), and the PASS that owns
    diagnostics reports it, because lowering itself has no reporting channel.

    ``array_reductions`` lists the array variables of this directive's
    reduction clauses that lowering resolved to packed element-buffer
    reductions; the construct expander in ``lowering/bound_omp.py`` turns
    them into the pack/view/unpack statements and rewrites the pragma's
    section reduction.  Empty for every ordinary directive.
    """
    payload: str = ""
    mapped: bool = True
    clauses: Optional[CppOmpClauseSet] = None
    array_reductions: Tuple[CppOmpArrayReduction, ...] = ()
    private_arrays: Tuple[CppOmpPrivateArray, ...] = ()


@dataclass
class CppReturn(CppStatement):
    """``return [value_expr];``.

    ``value_expr`` is the canonical return value — a typed ``CppExpression``.
    ``value`` (raw string) is auto-converted to ``CppLiteral`` in
    ``__post_init__``, except when empty (``""`` = bare ``return;``).
    (architecture audit M-1c).
    """
    value: str = ""                              # raw string (auto-converted)
    value_expr: Optional['CppExpression'] = None  # canonical typed expression

    def __post_init__(self) -> None:
        # Auto-convert legacy string value to CppLiteral value_expr.
        # Empty string = bare "return;" (no value).
        if self.value and self.value_expr is None:
            from alforce.cpp_ir.expressions import CppLiteral
            self.value_expr = CppLiteral(value=self.value)
            self.value = ""  # clear legacy field


# ═══════════════════════════════════════════════════════════════════
# Control flow
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppWhile(CppStatement):
    """``while (cond_obj) { body }``."""
    # ``None`` is a REAL state, not a placeholder: a Fortran ``DO WHILE`` whose
    # condition the lowering could not build emits the header without a
    # condition, and the emitter renders that as an empty string (see
    # emitter.py's ``if stmt.cond_obj else ""``).  Annotating these as bare
    # ``CppExpression`` claimed a condition that the type cannot guarantee.
    cond_obj: Optional[CppExpression] = None
    body: List[CppStatement] = field(default_factory=list)


@dataclass
class CppFor(CppStatement):
    """``for (init; cond_obj; incr) { body }``.

    ``init`` and ``incr`` are raw C++ syntax fragments (may include
    declarations like ``f2c_integer i = 1``).  ``cond_obj`` is a typed
    CppExpression (architecture audit N-3), or ``None`` for a header whose
    condition is absent — the same real state as ``CppWhile``.
    """
    init: str = ""
    cond_obj: Optional[CppExpression] = None
    incr: str = ""
    body: List[CppStatement] = field(default_factory=list)
    #: Name of the loop-control variable emitted under ``init`` as an ordinary
    #: assignment (a Fortran DO variable, declared in the enclosing scope);
    #: ``None`` for compiler-synthesized loops whose index is declared in
    #: ``init`` itself.  Consumers that reason about OpenMP data sharing read
    #: this instead of parsing the ``init`` fragment.
    iter_var: Optional[str] = None


@dataclass
class CppIf(CppStatement):
    """``if (cond_obj) { then_body } [else { else_body }]``."""
    cond_obj: Optional[CppExpression] = None
    then_body: List[CppStatement] = field(default_factory=list)
    else_body: List[CppStatement] = field(default_factory=list)


@dataclass
class CppGoto(CppStatement):
    """``goto label_N;`` or ``goto name;``."""
    label: int = 0
    name: str = ""             # non-empty for construct-name or string targets


@dataclass
class CppContinue(CppStatement):
    """``continue;`` — Fortran CYCLE equivalent for unnamed loops."""


@dataclass
class CppBreak(CppStatement):
    """``break;`` — Fortran EXIT equivalent for unnamed loops."""


@dataclass
class CppLabel(CppStatement):
    """``label_N:;`` — a numeric label for goto targets, or a named label."""
    label: int = 0
    name: str = ""             # non-empty for construct-name labels like "f2c_exit_outer"


@dataclass
class CppSwitch(CppStatement):
    """``switch (expr_obj) { case ... }``."""
    expr_obj: Optional[CppExpression] = None
    cases: List[CppCase] = field(default_factory=list)


@dataclass
class CppCase:
    """The labels and the body of one ``switch`` branch.

    ``value`` is the branch's first C++ case label (empty for ``default``);
    ``extra_labels`` holds any further labels that share the same body.  C++
    has no comma-separated label, and a Fortran ``CASE (1, 2)`` is ONE branch
    with a set of selector values, so it reaches C++ as consecutive labels on
    a single body (``case 1: case 2:``).  That body is a list owned by this
    node alone — it must never be shared with another ``CppCase`` (each
    branch owns its statements; sharing aliases them and a tree rewrite such
    as ``dedup_cpp_var_decls`` then edits one branch through the other).
    """
    value: str = ""                      # first case label ("" for default)
    body: List[CppStatement] = field(default_factory=list)
    is_default: bool = False
    extra_labels: List[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# Global variables / COMMON blocks
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppGlobalVar:
    """A global variable declaration (extern or definition)."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType(F2C_INTEGER_CTOR, 4))
    is_extern: bool = True
    is_static: bool = False  # file-scope static (for entry shared locals)
    is_constexpr: bool = False  # constexpr file-scope constant (e.g. PARAMETER)
    # A `constexpr` DEFINITION emitted in the .cpp (a PARAMETER at file
    # scope), as opposed to `is_constexpr`, whose value lives in the header.
    # Namespace-scope constexpr has internal linkage already, so no `static`.
    is_constexpr_def: bool = False
    alignas: str = ""                    # alignment specifier, e.g. "16" → `alignas(16)`
    module_name: str = ""                # parent module (non-empty → F2C_ABI_MODULE)
    init: Optional[str] = None
    #: Typed initializer.  Only a REFERENCE global (``type`` is a
    #: ``CppReferenceType``) uses it: the global is then an alias bound to
    #: storage another object owns, so its initializer is a C++ expression
    #: (an address cast into the shared storage), not a value literal.  Every
    #: other global keeps the ``init`` text form the existing call sites use.
    ref_init: Optional['CppExpression'] = None
    preproc_directive: str = ""
    is_ext_module_stub: bool = False
    is_common_view_only: bool = False
    common_block_sym: str = ""
    common_byte_offset: int = -1


@dataclass
class CppCommonBlock:
    """A COMMON block memory region.

    Emitted as common-symbol storage + per-function F2C_COMMON bindings.
    Storage: ``__attribute__((common)) char NAME_[SIZE];`` — the linker
    merges same-named common symbols across translation units (like
    Fortran .comm), so converted units share one allocation instead of
    accumulating one weak copy per unit in .bss.
    """
    name: str = ""                       # COMMON block name (e.g., "system")
    cpp_name: str = ""                   # mangled C++ name (e.g., "system_")
    size: int = 0                        # total bytes
    members: List[CppCommonMember] = field(default_factory=list)
    # Source-file identities (parse file_id) of the units that DECLARE this
    # block.  Per-file lowering uses this to decide which blocks a .cpp
    # actually owns: a unit with no COMMON statements must not emit
    # project-wide COMMON storage declarations (scope leakage, gap_alg01_2).
    # The per-file view is precomputed into ctx.file_common_blocks by
    # CommonLoweringPass (LLVM-style: analysis output, transform lookup).
    declaring_files: List[str] = field(default_factory=list)


@dataclass
class CppCommonMember:
    """A single variable within a COMMON block."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType(F2C_INTEGER_CTOR, 4))
    offset: int = 0
    is_array: bool = False
    array_extents: List[str] = field(default_factory=list)
    lower_bounds: List[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# DATA statement initializers
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppLambda(CppStatement):
    """A C++ lambda declaration: auto name = [&](params) -> ret { body };.

    A procedure that reaches itself (``is_recursive``) gets the same body
    under a type-known declaration instead — ``auto`` cannot be deduced for
    a lambda that names itself.

    ``capture`` is the closure's capture-default.  A CONTAINS (internal)
    subprogram becomes a lambda and sees its host's locals through Fortran
    host association (F2018 19.5.4), so lowering emits it with ``"&"``.
    ``""`` is the no-capture form, and is NOT a legitimate way to make a
    closure's address hand-out-able: a closure that captures nothing is
    convertible to a function pointer, but a body that references a host
    local then does not compile, and dropping the capture to obtain the
    conversion trades one Fortran property for another.  Publishing the
    address of a CAPTURING closure is the runtime's job
    (``f2c::proc_address``, ``runtime/abi_mangle.h``); callers whose closure
    is handed out leave ``capture`` at ``"&"`` too.
    """
    name: str = ""
    params: List[CppParam] = field(default_factory=list)
    body: List[CppStatement] = field(default_factory=list)
    return_type: Optional[CppType] = None  # None = void
    guarded_return_type: Optional['CppParam'] = None
    comment: str = ""
    capture: str = "&"
    #: Whether this internal procedure belongs to a call CYCLE — it reaches
    #: itself, directly or through sibling CONTAINS children (the lowering
    #: derives the answer from the siblings' call graph, so the Fortran
    #: ``RECURSIVE`` prefix is NOT what decides it: a cycle may be written
    #: without it).  Such a procedure cannot be an ``auto`` lambda — a
    #: lambda body naming its own variable requires a type ``auto`` is
    #: still deducing, which no reordering of the declarations can fix — so
    #: the emitter declares it as a type-known callable object instead.
    #: Emissions for non-recursive children are unchanged.
    is_recursive: bool = False
    #: Emit ONLY the recursive procedure's declaration (its name and type,
    #: no body).  Members of one cycle reference each other by name, and no
    #: ordering binds every name before its first user, so the lowering
    #: binds all of them first and reads their bodies afterwards; this is
    #: the "bind the name" half.  Requires ``is_recursive``: a declaration
    #: with no type to state (the non-recursive ``auto`` form) or with no
    #: separate body is not a declaration of anything, so the combination is
    #: rejected here rather than left to two layers to interpret.
    declare_only: bool = False

    def __post_init__(self) -> None:
        # One authority for the flag pair: the emitter and the validation
        # walker both branch on it, so a node that carries only half of it
        # would mean one thing to each.  A plain ``auto`` lambda declares
        # and defines in one statement and has no use for the flag.
        if self.declare_only and not self.is_recursive:
            raise ValueError(
                "CppLambda.declare_only requires is_recursive: only a "
                "recursive procedure has a declaration separate from its body")


# ═══════════════════════════════════════════════════════════════════
# I/O statements (typed CppIR nodes, architecture audit)
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppWriteStmt(CppStatement):
    """A WRITE / PRINT I/O statement — retains I/O semantics in CppIR.

    Fields:
        unit: I/O unit number (e.g. "6" for stdout).
        fmt: Format specifier or "*" for list-directed.
        items: Expressions to output.
        iostat_var: Optional IOSTAT variable name.
        err_label: Optional ERR label for error handling.
        advance: ADVANCE specifier ("YES"/"NO").
        rec: Direct-access record number (REC=).
        pos: Stream position (POS=, stream I/O) — the same input specifier
            CppReadStmt carries; a WRITE with POS= positions the connection
            even when it transfers no data items.
        internal_file: CHARACTER variable for internal WRITE.
        nml_group: NAMELIST group name.
        namelist_items: ``(name, value)`` per NAMELIST group member, where
            ``name`` is the DESIGNATOR the group's data lines use (``a``, and
            ``a%b`` for a component of a derived-type member — F2018
            12.6.4.8) and ``value`` is the lowered expression it names.
        unformatted: True for unformatted I/O.
        end_label: Optional END label (rare for WRITE, included for symmetry).
    """
    unit: str = "6"
    fmt: str = "*"
    fmt_expr: Optional['CppExpression'] = None
    # Whether the fmt_expr operand is CHARACTER (so its DATA is the format
    # text) or a numeric object holding a HOLLERITH format (so its own
    # storage bytes are).  Set by the lowering from the typed HIR, never
    # inferred from the rendered C++.
    fmt_expr_is_char: bool = True
    # Whether the fmt_expr operand is an ARRAY of CHARACTER, whose format
    # text is the CONCATENATION of its elements in array element order
    # (F2018 R1304: an array of characters is a character expression).  Set
    # by the lowering from the operand's type — never inferred from the
    # rendered C++ — because the binding that materializes the text differs
    # from the scalar one.
    fmt_expr_is_array: bool = False
    items: List['CppExpression'] = field(default_factory=list)
    # The file's INTEGER/REAL widths.  An unformatted WRITE widens a bare C++
    # integer literal to the Fortran default INTEGER type, whose name is now
    # explicit (f2c_i4 / f2c_i8), so the emitter needs the width rather than
    # a build-time macro.
    int_width: int = 4
    real_width: int = 4
    iostat_var: Optional[Union[str, 'CppExpression']] = None
    # IOMSG= (F2018 12.11.6): the CHARACTER variable the runtime states an
    # error message through.  Same name-or-expression shape as IOSTAT=.
    iomsg_var: Optional[Union[str, 'CppExpression']] = None
    err_label: Optional[int] = None
    end_label: Optional[int] = None
    advance: str = ""
    rec: Optional[str] = None
    pos: Optional[str] = None
    internal_file: Optional[str] = None
    # True when ``internal_file`` names a CHARACTER ARRAY (or a section of
    # one): its RECORDS are its elements in array element order (F2018
    # 12.6.2.2), so the emitter streams the formatted records across them
    # instead of writing one record into the whole object.
    internal_file_array: bool = False
    internal_file_lo: Union[int, 'CppExpression', None] = None  # substring range start (1-based)
    internal_file_hi: Union[int, 'CppExpression', None] = None  # substring range end (1-based, inclusive)
    nml_group: str = ""
    namelist_items: List[Tuple[str, 'CppExpression']] = field(default_factory=list)
    unformatted: bool = False


@dataclass
class CppDefinedIoWriteStmt(CppStatement):
    """A WRITE of a derived-type item through its DEFINED-I/O procedure.

    F2018 12.6.4.8: when a type declares ``generic :: write(formatted) => p``,
    a formatted or list-directed WRITE of an object of that type calls ``p``
    with the fixed dummy list ``(dtv, unit, iotype, v_list, iostat, iomsg)``
    instead of transferring the object's components.  ``iotype`` is the DT
    edit descriptor's own iotype string (``"DT"``, ``"DTabc"``) or
    ``"LISTDIRECTED"``; ``v_list`` is always empty (measured on both
    reference processors, which pass a zero-size array).

    ``internal_file`` names a CHARACTER internal-file target: the emitter
    then installs the runtime's internal unit around the call, so the
    procedure's own transfers land in that object (see the runtime's
    ``internal_io_begin`` / ``internal_io_end``).  ``unit`` is the external
    unit expression otherwise.
    """
    proc_symbol: str = ""
    #: The BINDING NAME to dispatch on instead of a static ``proc_symbol``
    #: (F2018 12.6.4.8.2 with 15.5.2.4): the generic's specific is DEFERRED,
    #: so which procedure performs the transfer is the DTV's DYNAMIC type's
    #: answer.  The address comes from the runtime's own binding table —
    #: ``poly_binding_addr``, published beside the struct — exactly as every
    #: other deferred reference does.  Empty when the specific names a
    #: procedure of this code, which is then called directly.
    dispatch_binding: str = ""
    #: The DTV expression the dispatch looks the binding up on: the
    #: polymorphic descriptor the item declares, which is what carries the
    #: dynamic-type tag.  Ignored when ``dispatch_binding`` is empty.
    dispatch_expr: Optional['CppExpression'] = None
    object_expr: Optional['CppExpression'] = None
    #: The object expression is a POINTER/ALLOCATABLE descriptor
    #: (``f2c::scalar_ptr``): the passed-object dummy is the plain type, so
    #: the TARGET crosses (``f2c::target_object``), never the descriptor.
    object_is_descriptor: bool = False
    #: ``object_expr`` is ALREADY the ABI slot expression for the passed
    #: object — the lowering built it through the same wrapper every other
    #: polymorphic actual uses (``abi.call_lowering.class_descriptor_arg``),
    #: because the DTV dummy is a ``class(t)`` descriptor and a plain object's
    #: address is not one.  Rendered as-is, with no ``(void*)(&(...))``
    #: wrapper of the emitter's own.
    object_is_abi_arg: bool = False
    unit: str = ""
    internal_file: Optional[str] = None
    iotype: str = "DT"
    iostat_var: Union[str, 'CppExpression', None] = None
    int_width: int = 4
    #: The record this call's transfers belong to continues past it
    #: (``ADVANCE='NO'`` semantics).  A defined-I/O procedure writes through
    #: the unit ITSELF, so whether its transfers end the record is a property
    #: of the CALL SITE's statement, not of the procedure — see
    #: ``terminate``.
    advance: str = ""
    #: The call ENDS its record.  False for a piece of a larger list-directed
    #: statement: the runtime's frame is opened with advance="NO" and closed
    #: WITHOUT a terminator, so the next piece continues the same record
    #: (measured: gap_dg_pr106731's ``print *, 'n=',n,automatic`` is ONE line
    #: on both reference compilers).
    terminate: bool = True
    #: This is a **READ**, not a WRITE.  The CALL is the same — F2018
    #: 12.6.4.8.2 gives the defined-I/O procedure one dummy list either way,
    #: and the procedure itself does the transferring through ``unit`` — so
    #: the two share this node and its emitter.  What differs is what the
    #: call site must NOT do around it: the list-directed SEPARATOR hook is an
    #: output device (it writes a space before the item's value), and running
    #: it before a read would consume input the procedure needs.
    is_read: bool = False
    #: The statement's ``IOMSG=`` variable.  The procedure writes its message
    #: into the CALL SITE's own buffer (the ``iomsg`` dummy), and Fortran
    #: code READS that variable after the statement — so the buffer has to be
    #: the caller's object, not a temporary the emitter discards (measured:
    #: gap_dg_dtio_4's ``read (10, fmt='(dt)', advance='no', iomsg=iomsg)
    #: udt1`` followed by ``if (iomsg.ne.'SUCCESS') STOP 1``).
    iomsg_var: Optional[str] = None


@dataclass
class CppIolengthStmt(CppStatement):
    """``INQUIRE (IOLENGTH = var) io-list`` — the list's storage length.

    F2018 R1216: the statement reports the number of file storage units the
    item list would occupy, so it transfers nothing.  ``length`` is the
    lowered length expression (a constant when every item's size is static —
    the common case — and a runtime sum of array capacities otherwise).
    """
    target: str = ""
    length: Optional['CppExpression'] = None
    int_width: int = 4


@dataclass
class CppReadStmt(CppStatement):
    """A READ I/O statement — retains I/O semantics in CppIR.

    Fields:
        unit: I/O unit number.
        fmt: Format specifier or "*" for list-directed.
        fmt_expr: The FMT= operand as an EXPRESSION, when it is one.
        items: Expressions to read into.
        iostat_var: Optional IOSTAT variable name.
        err_label: Optional ERR label.
        end_label: Optional END label for end-of-file.
        rec: Direct-access record number (REC=).
        pos: Stream position (POS=, stream I/O).
        internal_file: CHARACTER variable for internal READ.
        nml_group: NAMELIST group name.
        namelist_items: ``(name, value)`` per NAMELIST group member — see
            ``CppWriteStmt.namelist_items``; the value is the object the read
            assigns into.
        unformatted: True for unformatted I/O.

    ``fmt_expr`` mirrors ``CppWriteStmt.fmt_expr``.  F2018 R1211/R1209 makes
    the FMT= operand a ``default-char-expr``, so it is not always a literal or
    a bare name: ``read(str,'(I'//trim(digits)//')',iostat=ierr) ival`` has a
    concatenation there.  When it is an expression the C++ operand comes from
    the expression lowering (a concatenation yields ``std::string``), never
    from ``fmt`` — which holds only the literal text or the plain name.
    """
    unit: str = ""
    fmt: str = "*"
    fmt_expr: Optional['CppExpression'] = None
    # See CppWriteStmt.fmt_expr_is_char.
    fmt_expr_is_char: bool = True
    # See CppWriteStmt.fmt_expr_is_array.
    fmt_expr_is_array: bool = False
    items: List['CppExpression'] = field(default_factory=list)
    # The file's INTEGER/REAL widths.  An unformatted WRITE widens a bare C++
    # integer literal to the Fortran default INTEGER type, whose name is now
    # explicit (f2c_i4 / f2c_i8), so the emitter needs the width rather than
    # a build-time macro.
    int_width: int = 4
    real_width: int = 4
    iostat_var: Optional[Union[str, 'CppExpression']] = None
    # IOMSG= (see CppWriteStmt.iomsg_var).
    iomsg_var: str = ""
    err_label: Optional[int] = None
    end_label: Optional[int] = None
    # Non-advancing input (F2018 R1213): EOR= is the label an end-of-record
    # condition transfers to, SIZE= the variable receiving the number of
    # characters transferred.
    eor_label: Optional[int] = None
    # SIZE= takes the same two shapes IOSTAT= does: a bare name or a full
    # designator (``size=a(i)``) that the lowering renders.
    size_var: Union[str, 'CppExpression'] = ""
    # ADVANCE= (F2018 R1213).  ADVANCE='NO' leaves the connection inside the
    # record, so the next such statement continues it.
    advance: str = ""
    # DECIMAL= (F2018 R1215): 'POINT' / 'COMMA'.  It decides which character
    # is the decimal separator and therefore which one separates values in a
    # list-directed read ("3,5" is one value with DECIMAL='COMMA', two with
    # the default).
    decimal: str = ""
    decimal_expr: Optional['CppExpression'] = None
    rec: Optional[str] = None
    pos: Optional[str] = None
    internal_file: Optional[str] = None
    # See ``CppWriteStmt.internal_file_array``.
    internal_file_array: bool = False
    nml_group: str = ""
    namelist_items: List[Tuple[str, 'CppExpression']] = field(default_factory=list)
    unformatted: bool = False


@dataclass
class CppOpenStmt(CppStatement):
    """OPEN statement — typed specifiers for file opening.

    The emitter generates: f2c::open(unit).file("name").status("old")...;

    ``file`` holds string literal filenames (emitted with quotes).
    ``file_expr`` holds character expressions (emitted without quotes, e.g. variables).
    Only one should be set at a time; ``file_expr`` takes precedence.

    Every scalar-default-char-expr specifier (STATUS=, ACCESS=, FORM=,
    ACTION=, POSITION=, DELIM=, SIGN=, PAD=, BLANK= — F2018 R1209) follows the
    same literal/expression split: the plain ``<spec>`` field holds the
    quoted string literal, the ``<spec>_expr`` field holds a character
    expression (emitted unquoted) and takes precedence.
    """
    unit: str = ""
    file: str = ""
    file_expr: Optional['CppExpression'] = None
    status: str = ""
    status_expr: Optional['CppExpression'] = None
    access: str = ""
    access_expr: Optional['CppExpression'] = None
    form: str = ""
    form_expr: Optional['CppExpression'] = None
    recl: Optional[str] = None
    action: str = ""
    action_expr: Optional['CppExpression'] = None
    position: str = ""
    position_expr: Optional['CppExpression'] = None
    delim: str = ""
    delim_expr: Optional['CppExpression'] = None
    sign: str = ""
    sign_expr: Optional['CppExpression'] = None
    pad: str = ""
    pad_expr: Optional['CppExpression'] = None
    blank: str = ""
    blank_expr: Optional['CppExpression'] = None
    iostat_var: Union[str, 'CppExpression'] = ""
    newunit_var: Union[str, 'CppExpression'] = ""
    err_label: Optional[int] = None


@dataclass
class CppCloseStmt(CppStatement):
    """CLOSE statement.

    ``status`` holds the STATUS= string literal (emitted with quotes);
    ``status_expr`` holds a character expression (emitted without quotes,
    e.g. a variable).  ``status_expr`` takes precedence.
    """
    unit: str = ""
    status: str = ""
    status_expr: Optional['CppExpression'] = None
    iostat_var: Union[str, 'CppExpression'] = ""
    iomsg_var: str = ""  # IOMSG= (see CppWriteStmt.iomsg_var)
    err_label: Optional[int] = None


@dataclass
class CppInquireStmt(CppStatement):
    """INQUIRE statement — typed specifiers for file/unit inquiry.

    The emitter generates: f2c::inquire(unit).exist(x).opened(y)...;

    ``file`` holds string literal filenames (emitted with quotes).
    ``file_expr`` holds character expressions (emitted without quotes, e.g. variables).
    Only one should be set at a time; ``file_expr`` takes precedence.
    """
    unit: str = ""
    file: str = ""
    file_expr: Optional['CppExpression'] = None
    # Boolean/INTEGER specifiers
    exist_var: str = ""
    opened_var: str = ""
    named_var: str = ""
    number_var: str = ""
    recl_var: str = ""
    nextrec_var: str = ""
    # POS=/SIZE= are INTEGER INQUIRE queries (stream position, file size in
    # characters) — distinct from CppReadStmt.pos, the READ stream-position
    # INPUT (round-24 audit, F-8).
    pos_var: str = ""
    size_var: str = ""
    # String/CHARACTER specifiers
    name_var: str = ""
    sequential_var: str = ""
    direct_var: str = ""
    access_var: str = ""
    blank_var: str = ""
    formatted_var: str = ""
    form_var: str = ""
    # Round-25 audit, F4: these four are CHARACTER-valued INQUIRE queries and
    # were absent from this node entirely, so the lowering (a field-by-field
    # constructor) and the emitter (two literal sink lists) both dropped them
    # and `INQUIRE(UNIT=17, ACTION=ACT, ...)` emitted a bare `inquire(17)`.
    # The runtime inquiry builder gains matching sinks; OPEN already had the
    # same four, which is why they worked there and not here.
    action_var: str = ""
    position_var: str = ""
    delim_var: str = ""
    pad_var: str = ""
    unformatted_var: str = ""
    stream_var: str = ""
    err_label: Optional[int] = None
    iostat_var: Union[str, 'CppExpression'] = ""


@dataclass
class CppRewindStmt(CppStatement):
    """REWIND statement."""
    unit: str = ""
    err_label: Optional[int] = None
    iostat_var: Union[str, 'CppExpression'] = ""
    iomsg_var: str = ""  # IOMSG= (see CppWriteStmt.iomsg_var)


@dataclass
class CppBackspaceStmt(CppStatement):
    """BACKSPACE statement."""
    unit: str = ""
    err_label: Optional[int] = None
    iostat_var: Union[str, 'CppExpression'] = ""
    iomsg_var: str = ""  # IOMSG= (see CppWriteStmt.iomsg_var)


@dataclass
class CppEndfileStmt(CppStatement):
    """ENDFILE statement."""
    unit: str = ""
    err_label: Optional[int] = None
    iostat_var: Union[str, 'CppExpression'] = ""
    iomsg_var: str = ""  # IOMSG= (see CppWriteStmt.iomsg_var)


# ═══════════════════════════════════════════════════════════════════
# WHERE / FORALL constructs
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppWhereStmt(CppStatement):
    """WHERE construct — element-wise masked array assignment.

    Generates::
        for (i = 1; i <= N; i++) if (mask[i]) { body[i]; }

    When ``loop_bound`` is empty (nested WHERE), the loop is omitted
    and only the if-else chain is emitted.
    """
    loop_bound: str = ""              # _f2c_where_n = <this expression> (empty = nested WHERE)
    mask_var: str = ""                # element-wise mask expression (inside the loop)
    loop_var: str = "_f2c_wi"         # loop index variable name
    # Statements the construct needs BEFORE its loops.  A mask is an ARRAY
    # VALUE (F2018 10.2.3), and when it is not a plain whole-array name — a
    # vector-subscripted section, a section, an array expression — its
    # element count is a runtime value the loop bound has to read from the
    # value itself.  `mask_init` is that value, materialized once (the same
    # temporary Fortran associates a mask expression through), and
    # `mask_count` its element count.
    mask_init: Optional[str] = None
    mask_count: str = ""
    # Statements that must run ONCE before the sweep — the temporaries an
    # array VALUE used by a branch is materialized into.  Fortran evaluates
    # such a value once for the whole statement (F2018 10.2.1.3), and
    # re-evaluating it per position aliased the target the branch writes
    # (``where (m) z = z(4:1:-1)`` reversed in place).  They are statements
    # in their own right rather than text because their initializer is a
    # CppIR expression.
    prelude: List[CppStatement] = field(default_factory=list)
    # The file's INTEGER width: the loop index and trip count are default-kind
    # INTEGERs, named explicitly (f2c_i4 / f2c_i8) since the emitter builds
    # that declaration as text.
    int_width: int = 4
    body: List[CppStatement] = field(default_factory=list)
    elsewhere: List['CppElsewhere'] = field(default_factory=list)


@dataclass
class CppElsewhere:
    """ELSEWHERE [mask] branch within a WHERE construct."""
    mask: Optional[str] = None        # mask expression (None = ELSEWHERE)
    body: List[CppStatement] = field(default_factory=list)


# ── Statement-body attributes: the authority for "which CppIR attributes hold
# a nested body" ─────────────────────────────────────────────────────────
#
# The CppIR counterpart of HIR's CONSTRUCT_BODY_ATTRS, and the field-name view
# of the check in src/cpp_ir/validation._stmt_child_bodies.  A walker that
# rewrites bodies needs the ATTRIBUTE NAME (to assign the rewritten list
# back), which is why this yields names rather than lists.
#
# It lives here, beside the dataclasses, for the same reason the HIR one does:
# the layer that owns the node shape must be where "which fields are bodies"
# is decided.  Round-21 audit findings H-7/H-8 were two walkers in
# src/cpp_ir/transform.py that spelled their own list and never descended into
# CppWhereStmt — so a GOTO inside a WHERE body was invisible to the WRITE-hoist
# guard, and a duplicate declaration inside one survived dedup.
#
# tests/unit/test_cpp_stmt_body_attrs.py re-derives this by reflection and
# fails when a container class gains a body field that is not listed.
_BODY_ATTRS_BY_CLASS = {
    "CppCompound": ('stmts',),
    "CppPreprocessorChoice": ('arms',),
    "CppPreprocessorArm": ('body',),
    "CppFor": ('body',),
    "CppWhile": ('body',),
    "CppForallStmt": ('body',),
    "CppLambda": ('body',),
    "CppIf": ('then_body', 'else_body'),
    "CppWhereStmt": ('prelude', 'body', 'elsewhere'),
    "CppElsewhere": ('body',),
    "CppSwitch": ('cases',),          # a list of CppCase, each with .body
    "CppCase": ('body',),
}

CPP_CONTAINER_CLASSES = tuple(_BODY_ATTRS_BY_CLASS)


def cpp_stmt_body_attrs(stmt: object) -> Tuple[str, ...]:
    """The attribute names of *stmt* that hold nested statement lists.

    Empty for a leaf statement.  Use with ``getattr``/``setattr`` so a walker
    never names a body field itself::

        for attr in cpp_stmt_body_attrs(s):
            children = getattr(s, attr, None) or []
            setattr(s, attr, walk(children))
    """
    for cls_name, attrs in _BODY_ATTRS_BY_CLASS.items():
        cls = globals().get(cls_name)
        if cls is not None and isinstance(stmt, cls):
            return attrs
    return ()


@dataclass
class CppForallStmt(CppStatement):
    """FORALL construct — nested loop with optional mask.

    Generates::
        for (i = start; i <= end; i += step) {
            for (j = start; j <= end; j += step) {
                if (mask) { body; }
            }
        }
    """
    indices: List['CppForallIndex'] = field(default_factory=list)
    mask_var: Optional[str] = None     # mask expression variable
    body: List[CppStatement] = field(default_factory=list)
    # The file's INTEGER width — the loop indices are default-kind INTEGERs
    # whose declaration the emitter builds as text.
    int_width: int = 4


@dataclass
class CppForallIndex:
    """A single FORALL index dimension."""
    var: str = ""
    start: str = "1"
    end: str = "1"
    step: str = "1"
    start_expr: Optional[CppExpression] = None
    end_expr: Optional[CppExpression] = None
    step_expr: Optional[CppExpression] = None


# ═══════════════════════════════════════════════════════════════════
# Serialization helpers (architecture audit M-4)
# ═══════════════════════════════════════════════════════════════════

def _dataclass_to_dict(obj: Any) -> Any:
    """Recursively convert a dataclass instance to a plain dict.

    Each dict includes ``__type__`` set to the class name.
    Lists, dicts, and nested dataclasses are handled recursively.
    Primitive types (str, int, float, bool, None) pass through.
    """
    from dataclasses import fields, is_dataclass
    if not is_dataclass(obj):
        if isinstance(obj, list):
            return [_dataclass_to_dict(item) for item in obj]
        if isinstance(obj, dict):
            return {k: _dataclass_to_dict(v) for k, v in obj.items()}
        if hasattr(obj, 'to_dict'):
            return obj.to_dict()
        return obj

    result = {"__type__": type(obj).__name__}
    for f in fields(obj):
        val = getattr(obj, f.name)
        result[f.name] = _dataclass_to_dict(val)
    return result


# Registry of CppStatement subclasses for from_dict dispatch
_STMT_REGISTRY: dict = {}

# Registry of CppExpression subclasses (from src/cpp_ir/expressions)
_EXPR_REGISTRY: dict = {}

# Registry of non-statement CppIR dataclasses (CppCase, CppElsewhere, ...)
_AUX_REGISTRY: dict = {}


def _register_stmt_subclasses() -> None:
    """Populate _STMT_REGISTRY with all CppStatement subclasses."""
    import sys
    mod = sys.modules[__name__]
    for name in dir(mod):
        cls = getattr(mod, name)
        if isinstance(cls, type) and issubclass(cls, CppStatement) and cls is not CppStatement:
            _STMT_REGISTRY[cls.__name__] = cls


def _register_expr_subclasses() -> None:
    """Populate _EXPR_REGISTRY with all CppExpression subclasses."""
    from alforce.cpp_ir import expressions as _e
    for name in dir(_e):
        cls = getattr(_e, name)
        if isinstance(cls, type) and issubclass(cls, _e.CppExpression) \
                and cls is not _e.CppExpression:
            _EXPR_REGISTRY[cls.__name__] = cls


def _register_aux_subclasses() -> None:
    """Populate _AUX_REGISTRY with CppIR dataclasses that are neither
    CppStatement nor CppExpression subclasses (CppCase, CppElsewhere,
    CppForallIndex).  These are constructed from dicts during from_dict.
    """
    import sys
    mod = sys.modules[__name__]
    for name in dir(mod):
        cls = getattr(mod, name)
        if isinstance(cls, type) and cls.__module__ == __name__ \
                and hasattr(cls, '__dataclass_fields__'):
            if cls in _STMT_REGISTRY.values():
                continue
            _AUX_REGISTRY[cls.__name__] = cls
    from alforce.cpp_ir import expressions as _e
    for name in dir(_e):
        cls = getattr(_e, name)
        if (isinstance(cls, type) and cls.__module__ == _e.__name__
                and hasattr(cls, '__dataclass_fields__') and cls not in _EXPR_REGISTRY.values()):
            _AUX_REGISTRY[cls.__name__] = cls


def _ensure_registries() -> None:
    if not _STMT_REGISTRY:
        _register_stmt_subclasses()
    if not _EXPR_REGISTRY:
        _register_expr_subclasses()
    if not _AUX_REGISTRY:
        _register_aux_subclasses()


def _dataclass_from_dict(data: dict) -> Any:
    """Reconstruct a dataclass instance from a dict.

    Uses ``__type__`` for dispatch.  Handles four kinds of nodes:
      - CppStatement subclasses (statement registry)
      - CppExpression subclasses (expression registry)
      - auxiliary dataclasses (CppCase, CppElsewhere, CppForallIndex, ...)
      - CppType objects (delegated to ``cpp_type_from_dict``)

    Falls back to plain dict if the type is not found in any registry.
    """
    from alforce.cpp_ir.cpp_types import cpp_type_from_dict

    if not isinstance(data, dict) or "__type__" not in data:
        if isinstance(data, list):
            return [_dataclass_from_dict(item) for item in data]
        return data

    type_name = data["__type__"]
    _ensure_registries()

    cls = _STMT_REGISTRY.get(type_name) or _EXPR_REGISTRY.get(type_name) \
        or _AUX_REGISTRY.get(type_name)
    if cls is not None:
        kwargs = {}
        for key, val in data.items():
            if key == "__type__":
                continue
            kwargs[key] = _dataclass_from_dict(val)
        return cls(**kwargs)

    # Not a statement/expression/aux node — try the CppType deserializer.
    rebuilt = cpp_type_from_dict(data)
    if rebuilt is not data and not isinstance(rebuilt, dict):
        return rebuilt
    return {k: _dataclass_from_dict(v) for k, v in data.items()}
