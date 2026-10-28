"""
High-level Intermediate Representation (HIR) for alforce.

HIR sits between the Fortran AST (parse output) and the CppIR
(codegen input).  It represents Fortran program units with all
semantic information **explicitly resolved**:

- All IMPLICIT types resolved to explicit declarations
- All COMMON block layouts computed (byte offsets)
- All EQUIVALENCE aliases resolved to shared storage
- All ENTRY points expanded to independent functions
- All FORMAT statements lowered to runtime format strings
- All expressions annotated with resolved C++ types

HIR nodes use type-safe ``@dataclass`` with no dict fallback.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Set, Tuple
from enum import Enum, auto

from src.cpp_ir.cpp_types import CppType


# ═══════════════════════════════════════════════════════════════════
# Top-level unit
# ═══════════════════════════════════════════════════════════════════

class HirUnitKind(Enum):
    PROGRAM = auto()
    SUBROUTINE = auto()
    FUNCTION = auto()
    BLOCK_DATA = auto()
    MODULE = auto()
    # A SUBMODULE (F2018 R1416) is a scope of its own and is lowered with the
    # module machinery, but no USE statement may name it.  It is a distinct
    # kind rather than a flagged MODULE because the two answer the
    # "can this be USE-associated?" question differently, and every pass that
    # walks the USE graph must not find one.
    SUBMODULE = auto()


@dataclass
class HirUnit:
    """A single Fortran program unit after semantic analysis.

    This is the top-level HIR node.  A source file may produce
    multiple HirUnits (e.g. a file with PROGRAM + SUBROUTINEs).
    """
    kind: HirUnitKind = HirUnitKind.PROGRAM
    name: str = ""
    source_file: str = ""
    file_id: str = ""                      # parse result file identifier
    # ── Parameters (for SUBROUTINE / FUNCTION) ──
    params: List[HirParam] = field(default_factory=list)
    return_type: Optional[CppType] = None  # FUNCTION only
    result_name: str = ""  # RESULT variable name (empty if none)
    is_elemental: bool = False
    is_pure: bool = False
    is_bind_c: bool = False                   # BIND(C): C calling convention
    bind_c_name: str = ""                     # BIND(C, NAME='x'): C linker symbol
    # ── Module visibility (MODULE units only) ──
    private_default: bool = False              # bare `private` in module
    private_names: List[str] = field(default_factory=list)  # `private :: a, b`
    public_names: List[str] = field(default_factory=list)   # `public :: a, b`
    # ── Body ──
    body: List[HirStmt] = field(default_factory=list)
    # ── Contained subprograms ──
    contains: List[HirUnit] = field(default_factory=list)
    # ── ENTRY points (expanded later) ──
    entries: List[HirEntry] = field(default_factory=list)
    # The MODULE / SUBMODULE scope whose linker symbol this procedure is
    # emitted under, when that is NOT the unit that contains it.  A separate
    # module procedure implemented in a SUBMODULE is declared by an interface
    # block in an ANCESTOR scope (F2018 15.4.3.2 / 15.6.2.5), and the
    # declaring scope is what the compiler mangles the symbol with (measured
    # with ``nm``: interface in module ``a`` + body in ``submodule(a) a_b``
    # gives ``__a_MOD_b``, not a symbol naming ``a_b``).  Empty means "the
    # containing unit".
    module_scope: str = ""
    # ── Scope parents (SUBMODULE units only) ──
    # F2018 R1418: ``parent-identifier`` is ``ancestor-module-name
    # [: parent-submodule-name]``.  The chain these two spell is the set of
    # scopes a submodule's specification part extends — which is where an
    # interface body declaring one of its ``module procedure`` bodies may
    # live (15.4.3.2 / 15.6.2.5).
    ancestor_module: str = ""
    parent_submodule: str = ""

    @property
    def is_function(self) -> bool:
        return self.kind == HirUnitKind.FUNCTION

    @property
    def is_module_scope(self) -> bool:
        """Whether this unit OPENS a module-like scope (MODULE / SUBMODULE).

        The property the module machinery asks: which units have a
        specification part of module entities emitted under a scope-mangled
        linker symbol, and whose CONTAINS children are MODULE PROCEDURES
        rather than internal closures.  It is NOT the question "can a USE
        statement name this unit" — only ``kind == MODULE`` answers that.
        """
        return self.kind in (HirUnitKind.MODULE, HirUnitKind.SUBMODULE)


# ═══════════════════════════════════════════════════════════════════
# Symbols
# ═══════════════════════════════════════════════════════════════════

@dataclass
class HirSymbol:
    """A resolved variable/function symbol.

    All fields are fully resolved — no lazy lookups needed
    during lowering.
    """
    name: str = ""                     # lowercased Fortran name
    cpp_name: str = ""                 # C++ identifier (safe_ident applied)
    cpp_type: Optional[CppType] = None # resolved C++ type
    fortran_type: str = ""             # original Fortran type string
    # ── Storage class ──
    storage_class: str = ""            # "LOCAL" | "PARAM" | "COMMON" | "CRAY_POINTEE"
    is_parameter: bool = False
    is_save: bool = False              # SAVE attribute
    is_common: bool = False            # member of COMMON block
    common_name: str = ""              # COMMON block name
    common_offset: int = 0             # byte offset within COMMON block
    is_equivalence: bool = False       # shares storage via EQUIVALENCE
    equiv_base: str = ""               # base variable for EQUIVALENCE alias
    equiv_offset: int = 0              # byte offset from base
    is_external: bool = False          # EXTERNAL attribute (function defined elsewhere)
    # ── F90 POINTER / TARGET ──
    is_f90_pointer: bool = False       # POINTER attribute (F90 pointer)
    is_f90_target: bool = False        # TARGET attribute (can be pointed to)
    # ── Polymorphism ──
    # Declared ``CLASS(t)`` (F2018 R702): a POLYMORPHIC entity, whose dynamic
    # type may be the declared one or any extension of it.  The parser
    # records it where it reads the type-spec and then normalizes the name to
    # the equivalent ``TYPE(t)`` — the declared type is the same either way,
    # and only the polymorphism differs, so this flag is the sole authority
    # for it.  A ``class(t)`` VARIABLE and COMPONENT take the tag-carrying
    # descriptor (``runtime/f2c_class_desc.h``); a DUMMY's ABI shape is
    # ``HirParam.is_polymorphic``, decided from the same declaration.
    is_polymorphic: bool = False
    # ── F90 ALLOCATABLE ──
    is_allocatable: bool = False       # ALLOCATABLE attribute
    # ── F90 INTENT ──
    intent: str = ""                   # "IN" | "OUT" | "INOUT" (dummy args only)
    # ── Module visibility ──
    is_public: bool = False            # PUBLIC attribute / module default
    is_private: bool = False           # PRIVATE attribute / module member
    # ── Procedure attributes ──
    is_procedure: bool = False           # this name is a program unit / ENTRY (global scope)
    # ── Cray pointer ──
    is_cray_pointee: bool = False      # pointee of a Cray pointer
    cray_pointer_name: str = ""        # name of the Cray pointer variable
    # ── CHARACTER ──
    is_assumed_char: bool = False      # CHARACTER*(*) — assumed-length
    # ── Array ──
    is_array: bool = False
    dimensions: List[HirDim] = field(default_factory=list)
    # ── Role ──
    is_dummy: bool = False               # dummy parameter of a program unit
    # OPTIONAL dummy (F2018 8.5.18): the actual argument may be omitted, so
    # the ABI slot may be nullptr.  Recorded as a SYMBOL attribute beside
    # ``is_dummy`` — and not reconstructed from a unit's ``HirParam`` list by
    # each reader — because the question is asked about a name RESOLVED by
    # host association: an internal (CONTAINS) subprogram that names its
    # HOST's OPTIONAL dummy denotes the host's dummy (F2018 19.5.4), whose
    # ``_p_<name>`` ABI slot is the only thing the child's reference can be
    # lowered to.  Host lookup is BY SCOPE KEY (``host_chain`` /
    # ``lookup_in_key``), never by name: two same-named children of one file
    # would otherwise read whichever of them accumulated the name first.
    is_optional: bool = False            # OPTIONAL attribute on a dummy
    # ── Usage in the owning unit's scope ──
    # How this name is used inside its own program unit.  The unit's scope is
    # the semantic authority for "is this name a variable or a procedure":
    # a name called as a function (or referenced as a variable) inside the
    # unit is marked here, so lowering never needs to re-scan the HIR body.
    used_as_function: bool = False       # called as a function/subroutine in this unit
    used_as_variable: bool = False       # referenced as a variable in this unit
    # ── Statement function ──
    is_stmt_func: bool = False           # F(X) = ... statement function
    stmt_func_params: List[str] = field(default_factory=list)  # dummy arg names
    # ── Procedure dummy ──
    # The interface a ``PROCEDURE(iface) :: name`` dummy is declared with
    # (F2018 R1512), lowercased; empty for every other symbol.  The dummy's
    # own declaration states it, and it is the KEY to that interface's dummy
    # declarations, which is where a call THROUGH this dummy reads what its
    # dummies declare (``hir.iface_dummies``).  Recorded on the symbol rather
    # than re-scanned from HIR at the call site: name → attribute is the
    # symbol table's question (AGENTS.md §8).
    proc_interface: str = ""
    # What a CALL THROUGH this procedure entity RETURNS, for a
    # ``PROCEDURE(iface)`` declaration — the interface's result type, or the
    # ``declaration-type-spec`` form's own type (``procedure(character(len=5))
    # , pointer :: pp``).  Distinct from ``cpp_type``, which for a procedure
    # POINTER is its STORAGE (the opaque code address).  Published by
    # TypeDeclPass and read by the call lowering, so a call through a pointer
    # whose interface is a bare type-spec cannot lose its result type
    # (gap_dg_proc_ptr_23: a CHARACTER(5) result cast as fstring<1>).
    proc_result_type: Optional[CppType] = None
    # A ``PROCEDURE(iface) [, attrs] :: name`` declaration declares a
    # PROCEDURE POINTER (or a procedure dummy): its value is the entry point
    # itself, not data.  Recorded here because "is this name data or code?"
    # is a symbol-table question, and the shape of the declaration is not in
    # scope at the reference site.  Distinct from ``is_procedure`` (a program
    # unit / ENTRY point in the GLOBAL scope).
    is_proc_pointer: bool = False
    # ── INTRINSIC statement (F2018 10.1.6.3) ──
    # The name is declared INTRINSIC in its scoping unit, which is what a
    # generic interface of the same spelling may not override (10.1.6.2 p3).
    # Recorded on the symbol — the name→attribute authority — because the
    # answer is unit-scoped and a reference site cannot see the statement.
    is_intrinsic_name: bool = False
    # ── BIND(C) ──
    # A procedure DEFINED in the conversion set with the BIND(C) attribute
    # has that attribute in its linker symbol: the definition is emitted
    # under the bare C name (``unit_hir._resolve_return_and_name`` reads the
    # UNIT's own ``is_bind_c``), so every reference to it must spell the same
    # name.  Recorded on the symbol — the name→attribute authority — rather
    # than rebuilt from a table of interfaces, because a DEFINITION is not an
    # INTERFACE and the two answer different questions (the interface's
    # parameters are C types; the definition's are the converted ABI's).
    is_bind_c: bool = False
    bind_c_name: str = ""                 # BIND(C, NAME='x'): C linker symbol
    # ── Elemental ──
    is_elemental: bool = False           # ELEMENTAL function
    # ── Initial value ──
    init_value: Optional[HirExpr] = None
    init_value_str: str = ""            # pre-formatted C++ initializer string

    @property
    def declares_data(self) -> bool:
        """Whether this entry DECLARES the name as data, rather than meaning code.

        The question a name resolution asks when a spelling denotes both a
        variable somewhere and a procedure somewhere else (F2018 19.3: a
        declaration in the scoping unit that resolves the reference decides).
        It is deliberately NOT "does an entry exist": ``SymbolCollectorPass``
        mints a TYPELESS placeholder for a call-shaped name it cannot resolve
        yet (``_annotate_unit_usage``), and a placeholder is the ABSENCE of a
        declaration — treating it as one made a USE-imported module procedure
        answer as an external (measured:
        ``gap_char_dummy_shadow_module_array``'s ``callee`` was mangled
        ``F2C_ABI_PROC`` instead of the module's symbol).

        Data means: something with a declared type, that is not a procedure
        entity.  ``is_procedure`` covers a program unit / ENTRY point in the
        global scope, ``is_external`` an EXTERNAL or PROCEDURE-pointer
        declaration (both hold a code address), and ``is_stmt_func`` a
        statement function — which is code as well.
        """
        if (self.is_procedure or self.is_external or self.is_stmt_func
                or self.is_proc_pointer):
            return False
        return self.cpp_type is not None or bool(self.fortran_type)


@dataclass
class HirParam:
    """A subroutine/function parameter."""
    name: str = ""
    cpp_type: Optional[CppType] = None
    is_alternate_return: bool = False  # * label parameter
    is_assumed_char: bool = False      # CHARACTER*(*)
    is_optional: bool = False           # OPTIONAL attribute
    is_value: bool = False              # VALUE attribute (BIND(C) by-value)
    is_polymorphic: bool = False        # declared CLASS(t): a native caller
                                        # passes the {data, type_info}
                                        # descriptor, not the object address
    # ``PROCEDURE(iface), POINTER :: p`` — a procedure-POINTER dummy, i.e. a
    # POINTER OBJECT whose value is a code address (F2018 R1512 + 5.3.16),
    # not a procedure.  Unlike a plain procedure dummy (whose slot carries
    # the address itself), such a dummy is a VARIABLE of the caller: an
    # assignment to it (``p => abs``) defines the actual (15.5.2.4), so what
    # crosses the ABI is the address of the pointer object — the reference
    # compiler passes ``T (**p)()`` (verified with gfortran dump-tree:
    # ``void s_out (real(kind=4) (*<T685>) () * p)``).
    is_proc_pointer: bool = False
    # ── Presence semantics (F2018 15.5.2.12) ──
    # "A dummy argument ... is not present if it ... does not have the
    # ALLOCATABLE or POINTER attribute, and corresponds to an actual argument
    # that has the ALLOCATABLE attribute and is not allocated, or has the
    # POINTER attribute and is disassociated."
    #
    # The leading clause is the DUMMY's own attribute, so a call site that
    # decides presence from the ACTUAL's allocation state alone answers for
    # the wrong side of the rule: an unallocated ALLOCATABLE actual bound to
    # an ALLOCATABLE dummy IS present (measured on gfortran 15: the same
    # unallocated actual reports PRESENT = T through ``allocatable, optional
    # :: x(:)`` and F through ``optional :: x(:)``).  These two flags are
    # that clause, recorded where the declaration is resolved rather than
    # re-derived from the C++ type — an assumed-shape ALLOCATABLE dummy and a
    # plain assumed-shape one have the SAME ``f2c::array<T,N,f2c::abi>``
    # representation, so no type-shaped question can tell them apart.
    is_allocatable: bool = False        # dummy has the ALLOCATABLE attribute
    is_f90_pointer: bool = False        # dummy has the POINTER attribute


@dataclass
class HirEntry:
    """An ENTRY point within a subroutine/function."""
    name: str = ""
    params: List[HirParam] = field(default_factory=list)
    body_index: int = 0  # position in parent body where ENTRY appears
    # ``ENTRY name(...) RESULT(x)``: the entry's own result variable.  The
    # entry body assigns THIS name, so the lowering renames it to the C++
    # return slot (``_ret_<entry>_``) exactly as it renames a FUNCTION's
    # result.  Empty when the entry name itself is the result variable.
    result_name: str = ""


@dataclass
class HirDim:
    """A single array dimension bound (resolved).

    When both ``lower`` and ``upper`` are ``None`` and ``dim_expr`` is set,
    the dimension is a symbolic expression (e.g. another variable name).
    When ``dim_expr`` is also empty, the dimension is assumed-size (``*``).

    ``lower_expr`` / ``upper_expr`` carry non-trivial parsed bounds (e.g.
    ``A(0:MAX(2*2+6,25))`` → ``lower=0``, ``upper_expr=HirFunctionCall``).
    They are mutually exclusive with the plain int fields: a bound is either
    a constant, a symbolic string, or a full HIR expression.
    """
    lower: Optional[int] = None  # None = 1 (default)
    upper: Optional[int] = None  # None = assumed-size (*) or symbolic
    dim_expr: str = ""           # raw symbolic dimension expression (e.g. "size")
    lower_expr: Optional["HirExpr"] = None  # parsed non-trivial lower bound
    upper_expr: Optional["HirExpr"] = None  # parsed non-trivial upper bound
    # ``a(..)`` — ASSUMED RANK (F2018 R825).  The dimension list states no
    # bound at all: the rank is whatever the ACTUAL has, so it is not a
    # compile-time fact about this declaration.  Recorded beside the
    # assumed-shape marker it shares a spelling with (``dim_expr == ":"``),
    # because the two answer every rank question differently — a consumer
    # that cannot tell them apart answers "rank 1" for a dummy whose rank is
    # whatever the caller passed.
    assumed_rank: bool = False


# ═══════════════════════════════════════════════════════════════════
# Statements
# ═══════════════════════════════════════════════════════════════════

@dataclass
class HirStmt:
    """Base class for all HIR statements."""
    label: int = 0  # Fortran statement label (0 = none)
    source_loc: Any = None  # SourceLocation for diagnostics
    # Whether THIS file's build compiles this statement's source line
    # (``src/hir/branch_scope.py``).  ``True``: outside every conditional
    # group, or inside the group branch the build takes — the statement is
    # part of the program being built.  ``False``: inside a branch the build
    # does NOT compile, so it declares nothing of that program and no
    # per-name fact may be read from it (F2018 6.3.2 / the C preprocessor's
    # branch cut).  ``None``: nothing to decide — the file has no conditional
    # group, or the question could not be answered — which is also the state
    # of every statement a later pass synthesizes.
    compiled: Optional[bool] = None
    # The WHOLE-OBJECT intrinsic assignment a COMPONENT-WISE EXPANSION
    # belongs to (F2018 10.2.1.3), as its left-hand designator and the
    # ``(name, CppType)`` of the temporary the expansion materialized for the
    # source's right-hand expression (``None`` when the RHS was a plain
    # variable).  The expansion replaces the source statement, so the rules
    # the standard states about that assignment travel with it: 7.5.6.3(1)
    # finalizes the variable before it is defined, and 7.5.6.3(3)/(5)
    # finalizes the materialized result once the statement completes.
    # ``None`` for every statement that is not such an expansion.
    expansion_of: Optional[Any] = None
    expansion_temp: Optional[Any] = None


@dataclass
class HirAssignment(HirStmt):
    """Variable = Expression.

    ``is_stmt_func`` is set by StatementFunctionPass when this assignment
    is actually a Fortran statement function definition (e.g. F(X) = X+1).
    In that case, ``target`` is an ArrayRef whose indices are the dummy
    arguments, and ``value`` is the function body expression.
    """
    target: Optional[HirExpr] = None
    value: Optional[HirExpr] = None
    is_stmt_func: bool = False  # set by StatementFunctionPass
    is_assign_stmt: bool = False  # True for ASSIGN label TO var
    # The target was WRITTEN as an ASSOCIATE name that aliases a designator,
    # not as the designator itself.  F2018 19.5.1.6 makes such a name
    # non-allocatable even when its selector is, so an assignment through it
    # does NOT re-establish a deferred CHARACTER length the way 10.2.1.3
    # allows the selector's own name to.  The AST bridge resolves the alias
    # away (the target reads the SELECTOR's name by the time lowering sees
    # it), so the fact has to ride on the statement.
    via_associate_alias: bool = False


@dataclass
class HirCallArg:
    """A single argument in a CALL or function reference, with ABI class.

    The ``arg_abi`` class determines how the argument is passed via the void*
    ABI.  The vocabulary is owned by ``abi.arg_classes.ARG_ABI_CLASSES``, which
    cannot be imported here (``hir`` is above ``abi``) — so this docstring
    deliberately does NOT restate the members.  It used to, and the copy went
    stale: it named ``subroutine_dummy`` (which no producer emits) and omitted
    ``omitted`` and ``external_dummy`` (which producers do emit), so anyone
    checking against the documentation passed for the wrong reason.
    """
    expr: Optional[HirExpr] = None
    arg_abi: str = ""   # ABI classification (set by CallABIClassifierPass)
    char_len: int = 0   # hidden CHARACTER length (for CHARACTER*(*) args)
    # The descriptor an actual bound to a POLYMORPHIC array dummy crosses as:
    # the DUMMY's declared rank (0 when the dummy states none — an
    # assumed-rank one) and whether that rank is erased at run time.  Declared
    # here because ``as_written_call_arg`` rebuilds the slot from these very
    # facts for the expression spelling; an undeclared one raised
    # ``HirCallArg.__init__() got an unexpected keyword argument``
    # (measured: gap_dg_allocate_with_source_16).
    poly_rank: int = 0
    poly_assumed_rank: bool = False
    # The actual was written as a PARENTHESIZED GROUP (``foo((x), x)``).  The
    # parentheses make it an expression rather than a designator (F2018
    # R1520), so it has no definable storage: its value is copied to a
    # temporary across the call and writes by the callee never reach the
    # source object.  Recorded by the parser, which is the only layer that
    # still sees the parentheses — the expression parser drops them.
    parenthesized: bool = False
    # ``%VAL(expr)``: the actual crosses BY VALUE, whatever the callee
    # declares (legacy DEC/Intel extension).  A property of the ARGUMENT
    # SLOT, so it survives the keyword reordering that rebuilds the list.
    by_val: bool = False


@dataclass
class HirCall(HirStmt):
    """CALL subroutine(args)."""
    name: str = ""
    args: List[HirCallArg] = field(default_factory=list)
    alt_return_labels: List[int] = field(default_factory=list)
    # Fortran keyword arguments, as (dummy_name_lower, arg_index) pairs.
    # Lowering reorders ``args`` so each value lands on its named dummy —
    # without this ``CALL SHOW(1, C=3, B=2)`` passed 3 to B and 2 to C,
    # silently swapping the values (round-25 audit, F5).
    keyword_args: List[Any] = field(default_factory=list)
    # F2018 R1521 procedure-designator: when the CALLed procedure is a
    # derived type's procedure-pointer component, this holds the data-ref
    # that owns it (``test%test(error)`` → HirVariable('test')); ``name`` is
    # then the component name.  None for an ordinary named procedure.
    called_via: Optional[HirExpr] = None
    # The module DEFINING the procedure this reference was resolved to, when
    # that came from a GENERIC interface (GenericInterfaceResolvePass /
    # OperatorOverloadResolvePass).  An INTERFACE block's ``module procedure``
    # names must be module procedures of the module that declares the block
    # (F2018 R1507), so that module owns them — and the flat
    # ``module_proc_map`` (keyed by bare name, one owner per name) cannot say
    # which one when two modules define the same procedure name
    # (gap_dg_use_5: ``x`` and ``y`` both define ``sub``).  Empty when the
    # reference was not resolved through a generic.
    module_owner: str = ""
    # The module declaring the TYPE whose binding this CALL goes through,
    # when the reference is type-bound.  A binding's ``procedure-name`` is a
    # module procedure of the module containing the type (F2018 C774), so the
    # mangled symbol is chosen from here before the flat name-keyed map —
    # which holds one owner per bare name and picks the wrong module when two
    # declare the same procedure (``use_24``).  Empty for a direct call.
    binding_module: str = ""
    # True when this CALL is the lowering of an ASSIGNMENT statement through
    # a DEFINED assignment (``assignment(=) => s``, F2018 7.5.6.3(2)), set by
    # ``OperatorOverloadResolvePass``.  ``args[0]`` is the left-hand variable
    # and ``args[1]`` the right-hand expression, so the call site can apply
    # the rules that are about the STATEMENT rather than the call — in
    # particular the finalization of a function-result temporary after the
    # assignment completes (7.5.6.3(3)), which a plain CALL does not have.
    is_defined_assignment: bool = False


@dataclass
class HirIf(HirStmt):
    """IF block (logical IF or block IF).

    For arithmetic IF, use HirArithmeticIf.
    """
    condition: Optional[HirExpr] = None
    then_body: List[HirStmt] = field(default_factory=list)
    else_if_blocks: List[HirElseIf] = field(default_factory=list)
    else_body: List[HirStmt] = field(default_factory=list)
    endif_label: int = 0   # label on END IF statement


@dataclass
class HirElseIf(HirStmt):
    """ELSE IF block."""
    condition: Optional[HirExpr] = None
    body: List[HirStmt] = field(default_factory=list)


@dataclass
class HirArithmeticIf(HirStmt):
    """Arithmetic IF: IF(expr) neg, zero, pos."""
    condition: Optional[HirExpr] = None
    neg_label: int = 0
    zero_label: int = 0
    pos_label: int = 0


@dataclass
class HirDoLoop(HirStmt):
    """DO loop (counted or WHILE)."""
    var_name: str = ""          # loop variable (empty for DO WHILE / infinite)
    start: Optional[HirExpr] = None
    end: Optional[HirExpr] = None
    step: Optional[HirExpr] = None
    body: List[HirStmt] = field(default_factory=list)
    is_do_while: bool = False
    while_condition: Optional[HirExpr] = None
    terminal_label: int = 0     # shared terminal statement label
    construct_name: str = ""    # F90 construct name for CYCLE/EXIT


@dataclass
class HirGoto(HirStmt):
    """GOTO (unconditional, computed, or assigned)."""
    target_label: int = 0
    is_computed: bool = False
    computed_labels: List[int] = field(default_factory=list)
    computed_expr: Optional[HirExpr] = None
    is_assigned: bool = False
    label_variable: str = ""


@dataclass
class HirReturn(HirStmt):
    """RETURN [alternate_index]."""
    alternate_index: int = 0
    alternate_var: str = ""


@dataclass
class HirStop(HirStmt):
    """STOP [stop-code]."""
    #: A LITERAL stop-code (``stop 3``, ``stop 'msg'``): the message a lowering
    #: can emit directly.
    message: str = ""
    #: The stop-code as an EXPRESSION, for every form the literal does not
    #: cover.  F2018 R1162 admits a scalar-int-expr or a
    #: scalar-default-char-expr, so ``stop 1 + off`` selects an exit code at
    #: run time — the whole point of writing it, since a test reports WHICH
    #: assertion failed through that value (measured: gap_dg_finalize_38).
    code_expr: Optional[HirExpr] = None


@dataclass
class HirContinue(HirStmt):
    """CONTINUE (no-op, often a label target)."""
    pass


@dataclass
class HirCppDirective(HirStmt):
    """A C preprocessor directive line inherited verbatim into the C++.

    ``text`` is the full directive line (e.g. ``#ifdef F2C_TEST_MACRO``,
    ``#else``, ``#endif``).  Lowering emits it unchanged so the C++ compiler
    performs the same conditional branch cut as the Fortran build.
    """
    text: str = ""


@dataclass
class HirOmpDirective(HirStmt):
    """An OpenMP sentinelled directive (F2018 6.2), as a statement.

    ``payload`` is the directive text with the sentinel removed and any
    continuation lines joined (``parallel do reduction(+:acc)``).  Lowering
    translates it once, into the C pragma's spelling; nothing else in the
    pipeline is allowed to interpret it, because a directive that is
    interpreted twice is two answers.
    """
    payload: str = ""


@dataclass
class HirDeclaration(HirStmt):
    """Variable / type / COMMON / PARAMETER / IMPLICIT declaration.

    This covers ALL Fortran declaration forms.  The ``var_type``
    discriminates: "INTEGER", "REAL", "CHARACTER", "COMMON",
    "PARAMETER", "IMPLICIT", "SAVE", "EXTERNAL", "DIMENSION", etc.
    """
    var_type: str = ""                     # Fortran type keyword
    kind: int = 0                          # e.g. INTEGER*8 → kind=8
    kind_name: str = ""                    # unresolved kind-selector symbol name
                                           # (USE-imported PARAMETER constant)
    # The INQUIRY ``kind_name`` is the operand of: "KIND" for
    # ``type(KIND(x))``, "LEN" for ``type(LEN(x))``, "" for a bare symbolic
    # selector (whose own KIND answers).  KindResolutionPass is the reader
    # that must tell them apart (F2018 7.4.4.2 / 16.9.100).
    kind_inquiry: str = ""
    # The KIND selector as ONE unresolved expression, when it is an arithmetic
    # expression over names the parser could not fold (``integer(len(z)+1)``).
    # The expression analogue of ``length_expr``, and for the same reason:
    # ``kind_name`` states a SINGLE symbol whose declared kind answers, which
    # cannot spell ``len(z)+1`` — dropping such a selector made the
    # declaration silently take the build's default width (measured:
    # gap_dg_associate_49 under -i8, where ``integer(len(z)+1)`` became
    # INTEGER*8 and the program stopped on ``kind(a) .ne. 4``).
    kind_expr: Optional[HirExpr] = None
    length: int = 0                        # e.g. CHARACTER*10 → length=10
    length_name: str = ""                  # unresolved CHARACTER length-specifier
                                           # symbol (USE-imported named constant
                                           # or LEN() inquiry target) — resolved
                                           # by CharLenResolutionPass.
    length_inquiry: bool = False           # True when length is LEN(length_name).
    length_expr: Optional[HirExpr] = None  # unresolved CHARACTER length
                                           # specification expression (arithmetic
                                           # tree over literals and named
                                           # constants, e.g. ``10*JCARD_LEN``) that
                                           # could not be folded at parse time —
                                           # resolved by CharLenResolutionPass,
                                           # mirroring ``length_name``.
    length_deferred: bool = False          # True for CHARACTER(LEN=:) — the
                                           # length type parameter is deferred
                                           # (allocatable/pointer); the length is
                                           # set at ALLOCATE(CHARACTER(LEN=expr)).
    # True when var_type is an attribute/statement keyword, NOT a Fortran
    # type (PARAMETER / COMMON / DIMENSION / SAVE / EXTERNAL / NAMELIST /
    # IMPLICIT).  Computed once at AST→HIR time (the single Fortran-keyword
    # classification point); consumers read this instead of re-inlining the
    # keyword set (flang R802 attr-spec — these are attribute statements).
    is_meta: bool = False
    # For a ``var_type == "ASSOCIATE_TEMP"`` declaration: the selector was
    # written as a PARENTHESIZED group, so the associate name is a VALUE and
    # an array value is 1-based (F2018 11.1.3 + 9.7.1.1) rather than carrying
    # the designator's own bounds.  Recorded by the parser (which is the only
    # place the parentheses still exist) and carried here so the declaration
    # states the right shape.
    selector_parenthesized: bool = False
    # For a synthetic temp that holds the EVALUATED VALUE of an assignment's
    # right-hand side: the temp is an object, never an association.  F2018
    # 10.2.1.3 states the statement over ``expr``'s VALUE, which is why the
    # temp must not alias the variable being defined — a temp that aliases it
    # makes the expansion read back the element it just overwrote (measured:
    # gap_dg_defined_assignment_12's ``j = j_ptr()``, where ``j_ptr`` returns
    # a pointer to ``j`` itself).  An ASSOCIATE selector's temp is the
    # opposite case and legitimately aliases (F2018 11.1.3).
    value_temp: bool = False
    variables: List[HirSymbol] = field(default_factory=list)
    common_name: str = ""                  # for COMMON blocks
    implicit_rules: dict = field(default_factory=dict)  # first_letter → (type, kind)
    attributes: List[str] = field(default_factory=list)  # SAVE, PARAMETER, ALLOCATABLE...


@dataclass
class HirStructureMember:
    """A single member in a STRUCTURE / TYPE definition."""
    name: str = ""
    var_type: str = "INTEGER"
    kind: int = 0
    kind_name: str = ""  # KIND selector symbol (REAL(DOUBLE)) that could not
                         # be folded at parse time; resolved by
                         # KindResolutionPass before TypeDeclPass maps the
                         # member (mirrors Declaration.kind_name).
    char_len: int = 0
    length_name: str = ""  # CHARACTER length specifier symbol that could not
                           # be folded at parse time (a USE-imported named
                           # constant, or the target of a LEN() inquiry);
                           # resolved by CharLenResolutionPass before
                           # TypeDeclPass maps the member (mirrors
                           # HirDeclaration.length_name).
    length_inquiry: bool = False  # True when the length is ``LEN(<length_name>)``
                           # (mirrors HirDeclaration.length_inquiry).
    length_expr: Any = None  # unresolved CHARACTER length specification
                           # expression (HIR expression tree, mirrors
                           # HirDeclaration.length_expr).
    dimension: list = field(default_factory=list)  # raw dimension specifiers
    initial_value: Any = None
    is_pointer: bool = False
    is_allocatable: bool = False
    # Declared ``CLASS(t)`` (F2018 R702): the component is POLYMORPHIC, so it
    # takes the tag-carrying descriptor beside its declared type — see
    # ``HirSymbol.is_polymorphic``.  The declared type name is normalized to
    # the equivalent ``TYPE(t)``, so this flag is the only place the
    # polymorphism survives.
    is_polymorphic: bool = False
    # Procedure-pointer component (F2018 R741) declared NOPASS.  Only
    # meaningful when *var_type* is ``PROCEDURE(iface)`` — see
    # ``ast_nodes.TypeMember.nopass``.
    nopass: bool = False
    # The component's ``PASS(arg-name)`` spec (F2018 R742): WHICH interface
    # dummy receives the object.  Empty means the first — see
    # ``ast_nodes.TypeMember.pass_arg``.
    pass_arg: str = ""


@dataclass
class HirStructureBinding:
    """A type-bound procedure binding declared in a TYPE's CONTAINS block.

    ``name`` is the binding name (what a caller writes after ``%``) and
    ``target`` the procedure it is bound to.  It belongs to the structure
    definition that declares it — the same structure ``members`` belongs to —
    so a member access resolves through the declared type, never through a
    name-keyed side table (F2018 R446: the binding is a component of the
    derived type).  ``pass_arg`` is the ``PASS(arg-name)`` spec's dummy name
    (F2018 R447): WHICH dummy of the target is the passed object, empty when
    the spec was omitted (the target's first dummy).  A binding declared as an
    OPERATOR keeps the operator's own spelling as its ``name``
    (``generic :: operator(.in.) => s`` records ``"operator(.in.)"``), because
    that IS the name a reference writes.
    """
    name: str = ""
    target: str = ""
    nopass: bool = False
    pass_arg: str = ""
    generics: List[str] = field(default_factory=list)
    #: The interface-name from ``procedure (iface-name) :: binding`` (R446),
    #: empty when absent.  A DEFERRED binding has no ``=> target``, so this is
    #: the only identification of its procedure — and the interface statement
    #: is that procedure's declaration (F2018 15.4.3.2).
    iface: str = ""
    #: ``DEFERRED`` (R446): the binding binds no procedure of this code — the
    #: implementing procedure is chosen by the dynamic type.  A DEFINED-I/O
    #: generic that dispatches to such a specific cannot be called statically.
    deferred: bool = False


@dataclass
class HirStructureDef(HirStmt):
    """A STRUCTURE / TYPE definition (F77 STRUCTURE or F90 TYPE)."""
    name: str = ""
    members: List[HirStructureMember] = field(default_factory=list)
    # Type-bound procedure bindings (HirStructureBinding), from the type's
    # CONTAINS block.
    bindings: List[HirStructureBinding] = field(default_factory=list)
    # FINAL procedure names declared in the type's CONTAINS block
    # (``final :: s1, s2``, F2018 R454), lowercased, in declaration order.
    # They are not bindings: finalization INVOKES these subroutines when an
    # object of the type is finalized (F2018 7.5.3.2 / 9.7.3.2), so no
    # reference can name them as ``%binding``.  This is the one place the
    # list lives — the call sites (scope exit, DEALLOCATE, assignment,
    # dummy entry) ask ``src/hir/finalize.py`` about the declared type.
    finals: List[str] = field(default_factory=list)
    # EXTENDS(parent) (F2018 7.5.1): the parent type's name, empty when the
    # type is not an extension.  A child object CONTAINS the parent component,
    # so every parent component is a component of the child — the fact the
    # member lookup walks up the chain for.
    extends: str = ""
    #: The type statement's own access-spec — ``"public"`` / ``"private"`` /
    #: ``""`` (absent).  F2018 8.4.1.2 makes an ``access-spec`` in the type
    #: declaration the entity's access attribute; for a type in a module whose
    #: bare ``private`` sets the default it is the ONLY statement of that
    #: fact, because the name never enters the module's ``public ::`` list.
    #: A visibility reader that consulted only that list hid a public type,
    #: and with it the generic INTERFACE carrying the type's name.
    access: str = ""
    #: The MODULE whose scoping unit declares this type, lowercased; empty
    #: when the type is declared outside a module (a subroutine's local
    #: type).  A type-bound procedure's ``procedure-name`` is the name of an
    #: accessible module procedure (F2018 C774), so the module containing the
    #: type — not whichever module happens to own that bare name first — is
    #: what a binding's target resolves in (``use_24``: ``mod1`` and ``mod2``
    #: both define ``my_get``).
    module: str = ""


@dataclass
class HirInterfaceBlock(HirStmt):
    """An INTERFACE block mapping a generic name to specific procedures."""
    name: str = ""                       # generic interface name
    procedures: List[str] = field(default_factory=list)  # specific procedure names
    #: The subset of ``procedures`` named by a ``module procedure`` statement.
    #: Those are module procedures of the module DECLARING the block
    #: (F2018 R1507), so that module owns their symbol.  Every OTHER specific
    #: is named by an interface BODY (``subroutine s(...) ... end``), which
    #: describes an EXTERNAL procedure the module merely declares — the
    #: block's module owns no symbol for it.
    module_procedures: List[str] = field(default_factory=list)
    bind_c_names: Dict[str, str] = field(default_factory=dict)  # proc → C symbol
    bind_c_params: Dict[str, list] = field(default_factory=dict)  # proc → [(param, cpp_type_str, is_value)]
    # proc → the C++ type its result crosses as (``f2c_r8`` for a
    # ``real(c_double)`` result).  The result declaration is in the interface
    # body, so the true return type is captured here.
    bind_c_result: Dict[str, str] = field(default_factory=dict)
    # proc → Fortran result type of a TYPE-PREFIXED interface function
    # (``LOGICAL FUNCTION SELECT_PROC_TYPE(...)`` → "LOGICAL").  A
    # ``PROCEDURE(SELECT_PROC_TYPE) :: SELECT`` declaration resolves its
    # dummy's result type through this — the prefix is the only place it is
    # written down.
    proc_return_types: Dict[str, str] = field(default_factory=dict)
    #: interface procedure → {entity name → that entity's declared
    #: DIMENSIONS, converted}.  An interface body declares its FUNCTION's
    #: RESULT like any other entity (``complex(dp) :: ugly(3*n+2)``), and
    #: that declaration is the ONLY place an interface-returned ARRAY says so
    #: — F2018 15.4.3.2 makes the body the procedure's declaration, and R1521
    #: leaves the result out of the dummy list.
    #:
    #: Converted (``HirDim``) rather than the raw parse, because the extents
    #: are a specification expression (7.5.2) that a call site must render
    #: against ITS actuals — ``3*n+2`` over the callee's dummy ``n`` — and
    #: only the shared ``dim_expr.array_layout`` can do that.  It is the same
    #: kind of fact, recorded the same way, as ``proc_return_types`` beside
    #: it; ``proc_param_dims`` keeps the raw form its own reader consumes.
    proc_result_dims: Dict[str, Dict[str, list]] = field(default_factory=dict)
    #: interface procedure → {dummy name → declared type text}.  What a call
    #: through a ``procedure(iface)`` dummy binds its actuals by.
    proc_param_types: Dict[str, Dict[str, str]] = field(default_factory=dict)
    #: interface procedure → {dummy name → rank}.  A ``class(*)`` dummy's
    #: rank selects the descriptor the call site builds (scalar or array).
    proc_param_ranks: Dict[str, Dict[str, int]] = field(default_factory=dict)
    #: proc_name → {dummy name → CHARACTER length} (-1 assumed, -2 deferred,
    #: N fixed, 0 not a CHARACTER), from the same entity declarations.  Part
    #: of the dummy's type, not an attribute.
    proc_param_lengths: Dict[str, Dict[str, int]] = field(default_factory=dict)
    #: proc_name → {dummy name → dimension spec list}, the SHAPE the interface
    #: body wrote (not only its rank).
    proc_param_dims: Dict[str, Dict[str, list]] = field(default_factory=dict)
    # proc → the interface procedure's DUMMY declarations in dummy-argument
    # order: ``[(dummy_name_lower, (attr, ...)), ...]`` with *attr* the
    # attribute words the body declared (``("POINTER", "INTENT")``).  An
    # interface body IS the procedure's declaration (F2018 15.4.3), so this
    # is the only statement of its dummies' attributes when the procedure is
    # reached through a ``PROCEDURE(iface) :: name`` dummy — the fact an ABI
    # decision keyed on the callee's declaration reads
    # (``hir.iface_dummies``).
    proc_params: Dict[str, list] = field(default_factory=dict)


@dataclass
class HirUseStmt(HirStmt):
    """A Fortran USE statement importing a module's public symbols."""
    module_name: str = ""                # lowercased module name
    only_flag: bool = False              # True if ONLY: clause present
    rename_pairs: List[tuple] = field(default_factory=list)  # [(local_name, original_name), ...]


@dataclass
class HirBlockEnd(HirStmt):
    """The termination point of a BLOCK construct (F2018 R807 END BLOCK).

    ALForce has no block scoping, so the bridge FLATTENS a BLOCK's body into
    its enclosing body (``ast_to_hir._convert_body``).  Flattening erases
    the one fact the standard still attaches to the construct: 9.7.3.2(3)
    finalizes a nonpointer nonallocatable local variable of a BLOCK
    construct immediately before it would become undefined due to the
    construct's termination.  Without this marker that finalization could
    only happen at the nearest scope the lowering still had — the unit's
    end — which is a different point in the program (measured:
    gap_dg_finalize_50's ``block_end`` read its tally before the object was
    finalized, and its single failing assertion is that tally).

    ``variables`` are the construct's OWN declared entities, in declaration
    order: exactly the entities whose scope this statement ends.  A name the
    construct does not declare (a host-associated one) is not here — its
    scope does not end at this point.  A nested construct states its own
    entities on its own marker, so the two lists are disjoint.

    The entities are the DECLARATIONS' own ``HirSymbol`` snapshots — the
    same objects the declaration statements in the flattened body hold —
    not names to be looked up again.  Which of them the standard finalizes,
    and how, is then decided by ``final_hir`` from that declaration, on the
    same rule the unit-exit case uses, so the two scopes cannot disagree.
    """
    variables: List[HirSymbol] = field(default_factory=list)


@dataclass
class HirCycle(HirStmt):
    """CYCLE [construct_name]."""
    construct_name: str = ""


@dataclass
class HirExit(HirStmt):
    """EXIT [construct_name]."""
    construct_name: str = ""


@dataclass
class HirSelectCase(HirStmt):
    """SELECT CASE construct.

    ``end_label`` is the label written on ``END SELECT``: a GOTO target that
    denotes the point just after the construct (F2018 11.1.6.2), the same
    fact ``HirIf.endif_label`` states for ``END IF``.
    """
    expression: Optional[HirExpr] = None
    cases: List[HirCase] = field(default_factory=list)
    default_body: List[HirStmt] = field(default_factory=list)
    end_label: int = 0


@dataclass
class HirCase(HirStmt):
    """A CASE branch within SELECT CASE."""
    selectors: List[HirCaseSelector] = field(default_factory=list)
    body: List[HirStmt] = field(default_factory=list)


@dataclass
class HirSelectType(HirStmt):
    """SELECT TYPE / SELECT RANK construct (F2018 11.1.3).

    ``selector`` is the selector expression; ``name`` is the associate name
    that denotes it inside the branches (the written one, or the selector's
    own name).  ``branches`` replaces SELECT CASE's selector values with type
    guards; ``default_body`` is ``CLASS DEFAULT`` / ``RANK DEFAULT``.

    ``bind_name`` is the C++ identifier the associate name RESOLVES to: a
    synthetic designator holding the selector's value, which the branches
    then shadow with a view of the guard's type (F2018 11.1.3).  It is empty
    when the selector is not a designator this build can alias.
    """
    selector: Optional[HirExpr] = None
    name: str = ""
    bind_name: str = ""
    is_rank: bool = False
    branches: List["HirTypeBranch"] = field(default_factory=list)
    default_body: List[HirStmt] = field(default_factory=list)


@dataclass
class HirTypeBranch(HirStmt):
    """One guarded branch of SELECT TYPE / SELECT RANK.

    ``kind`` is ``"type_is"``, ``"class_is"`` or ``"rank"``.  ``spec`` is the
    guard's type-spec text (lowercase, whitespace-free: ``integer``,
    ``character(*)``, ``mytype``); ``rank`` is the requested rank for a
    ``RANK(n)`` guard (``None`` for ``RANK(*)``).

    ``decided`` is the answer when the guard is decidable from the
    selector's DECLARED type (``True``/``False``), and ``None`` when the
    answer needs the DYNAMIC type.  ``undecidable`` carries the reason for
    the None case so the consumer reports it rather than picking a branch.
    It is filled by ``SelectTypeGuardPass`` — the type layer, which owns both
    the declared type and the EXTENDS chain.

    ``dynamic`` distinguishes the two reasons ``decided`` is ``None``: True
    means the guard IS answerable — at run time, by the type tag the
    selector's descriptor carries (``runtime/f2c_class_desc.h``) — and the
    lowering emits the test plus the guard-typed binding of the associate
    name.  False is the refusal ``undecidable`` explains.

    ``tag_expr`` / ``tag_kind`` are the guard's dynamic-type token, and
    ``guard_cpp_type`` the C++ type the associate name takes inside the
    branch (F2018 11.1.3).  All three are the TYPE layer's answers
    (``type_mapping.poly_tag_for_guard_spec``); the lowering only emits them.
    """
    kind: str = ""
    spec: str = ""
    rank: Optional[int] = None
    body: List[HirStmt] = field(default_factory=list)
    decided: Optional[bool] = None
    undecidable: str = ""
    dynamic: bool = False
    tag_expr: str = ""
    tag_kind: int = 0
    guard_cpp_type: Any = None


@dataclass
class HirCaseSelector:
    """A single case value or range."""
    is_default: bool = False
    low: Optional[HirExpr] = None
    high: Optional[HirExpr] = None


# HirIoStmt attributes holding character expressions for char-expr I/O
# specifiers (F2018 R1209 scalar-default-char-expr: STATUS=, ACCESS=, FORM=,
# ACTION=, POSITION=, DELIM=, SIGN=, DECIMAL=, PAD=, BLANK=).  Visitors that walk specifier
# expressions must cover every attribute in this tuple.
HIR_IO_CHAR_EXPR_ATTRS = ("status_expr", "access_expr", "form_expr",
                          "action_expr", "position_expr", "delim_expr",
                          "sign_expr", "decimal_expr", "pad_expr",
                          "blank_expr")

# ── Sub-expression attributes: the authority for "which HIR attributes hold
# a child expression" ────────────────────────────────────────────────────
#
# Every walker that recurses through the HIR (call scanning, ABI
# classification, name collection, interface resolution) needs the same fact:
# which attribute of a node holds a sub-expression, or a list of them.  Each
# such walker used to spell that list out for itself, and each copy was
# incomplete in a different way — so a call reached through an attribute
# missing from whichever copy governed its code path was silently dropped,
# while the same call reached through a listed attribute worked.
#
# The measured cost of that, round-20 audit group C finding 2:
#
#     X = FF(C)        → f2c_r4 FF_(void*, void*);   call passes 2 slots
#     PRINT *, FF(C)   → f2c_r4 FF_(void*);          call passes 1 slot
#     g++: error: too many arguments to function 'f2c_r4 ff_(void*)'
#
# ``io_list``/``fmt_expr``/``file_expr`` were absent from
# ``call_counts._scan`` and ``call_abi_classifier._classify_stmt`` — the two
# walks that decide the calling convention — so a call in an I/O statement
# contributed neither its hidden CHARACTER length slot nor its arguments to
# the callee's declared slot count.  When such a site is the *only* site the
# count shrinks to match it and the build SUCCEEDS: the callee then reads a
# length the caller never pushed, which is silence rather than an error.
#
# The tuples below are the single definition, and they live beside the
# dataclasses they describe: the HIR layer owns its own node shape, so a
# walker in ``src/passes`` must not be where "which fields are children" is
# decided.  tests/unit/test_hir_child_attr_completeness.py re-derives both
# sets by reflection over the dataclasses — adding a child field without
# listing it here fails a test instead of silently dropping calls.
#
# A walker must guard on the VALUE's type, not assume an attribute's name
# implies a node: ``HirIoStmt.rec`` is normally an int record number and
# ``HirIoStmt.io_list`` items may be plain strings.

# Scalar attributes holding one expression.
HIR_EXPR_CHILD_ATTRS = (
    'left', 'right', 'operand',                          # operators
    'target', 'value', 'expr',                           # references
    'start', 'end', 'step', 'low', 'high',               # ranges and bounds
    'lower_expr', 'upper_expr', 'target_substr_lo', 'target_substr_hi',
    'condition', 'while_condition', 'computed_expr',     # construct heads
    'expression', 'selector', 'mask', 'length_expr', 'char_len', 'init_value',
    # A KIND selector spelled as an ARITHMETIC expression over names
    # (``integer(len(z)+1)``) — the expression analogue of ``length_expr``,
    # so a call or a name inside it reaches every walker the same way.
    'kind_expr',
    # ALLOCATE's R928 alloc-opt expressions.  They live on the STATEMENT, like
    # ``stat_var`` — the alloc-opt-list is a sibling of the allocation list —
    # so a walker that descends only through ``allocations`` never sees them.
    'source', 'mold',
    # ERRMSG= is the same kind of statement-level alloc-opt (R928 for
    # ALLOCATE, R933 for DEALLOCATE): a CHARACTER variable reference whose
    # name must be seen by every walker, exactly as the two above are.
    'errmsg',
    # I/O: the format expression, the record number and the internal-file
    # expression — plus the F2018 R1209 character-expr specifiers.  These are
    # the ones whose absence caused the defect: a call in an I/O statement
    # was counted in one context and not another.
    'fmt_expr', 'rec', 'file_expr',
    # F2018 R1521 / R1033 data-ref positions: the owner of a called
    # procedure-pointer component (``CALL test%test(error)``) and the target
    # of a component pointer assignment (``self%collect => f``).  Both hold
    # an expression tree, so a call or a name inside them must reach every
    # walker through the authority like any other child.
    'called_via', 'pointer_target',
    # A DATA statement's target when it is a DESIGNATOR rather than a plain
    # name (``data a%p / i /``, F2018 R765): an expression tree whose names
    # and calls must reach every walker exactly like the two above.
    'target_designator',
    # STOP's stop-code when it is not a literal (F2018 R1162 admits a
    # scalar-int-expr or scalar-default-char-expr): ``stop 1 + off`` names
    # ``off`` and could name a call, so it is a child expression like any
    # other and every walker must descend through it.
    'code_expr',
    *HIR_IO_CHAR_EXPR_ATTRS,
)

# Attributes holding a LIST of expressions (subscripts, array-constructor
# elements, I/O lists, ALLOCATE object lists, DATA values).
HIR_EXPR_ITEM_ATTRS = (
    'indices', 'elements', 'io_list', 'allocations', 'shape', 'array_bounds',
    'targets', 'pairs', 'array_values', 'selectors',
)

# ── Class-keyed expression authority ─────────────────────────────────────
#
# The two tuples above are FLAT and NAME-KEYED, and that is a real defect,
# not a style preference (round-24 audit):
#
#   * ``'shape'`` in HIR_EXPR_ITEM_ATTRS means "SOME node has a shape", not
#     "``HirAllocation`` has a shape".  A walker does
#     ``getattr(stmt, 'shape', None)``, gets ``None`` — because the field is
#     on the wrapper ``HirAllocation``, not on the statement — and silently
#     moves on.  "Not on this class" and "not on this node" are
#     indistinguishable, and the silent one is the wrong answer.
#   * The wrapper positions that DO work today work by NAME COLLISION and
#     only for walkers that recurse blindly into any list.  The
#     isinstance-dispatch walkers (call_abi_classifier, cross_file,
#     implicit_resolver) drop them, which is why identical constructs behave
#     differently depending on which pass looks at them.
#
# Measured: 43 (walker, position) pairs where a call or a name is silently
# dropped — see tests/unit/test_hir_expr_positions.py.  The consequences are
# a unit that emits no .cpp at all (H007), a generated file with no #include
# (does not compile), and a call site whose ABI slot count disagrees with its
# own declaration.
#
# This map is CLASS -> the fields on THAT class that hold an expression, a
# list of expressions, or a wrapper carrying them.  "Field not on this class"
# is now unrepresentable rather than a silent ``None``, and every walker can
# ask one question: what are this node's expression positions?

# --- reflected from the annotations ---
#
# Every HirExpr-bearing field is annotated in exactly one of three shapes
# (``Optional[HirExpr]``, ``List[HirExpr]``, ``List[Optional[HirExpr]]``),
# which was verified by reflection over all 56 dataclasses in this module —
# so the annotation IS a usable oracle for those.
_EXPR_ANNOTATION_SHAPES = ('HirExpr',)

# --- NOT usable as an oracle: fields that really hold expressions but are
# annotated ``Any``/``list`` (or not at all).  Reflection cannot see these,
# so each one is declared here by hand.  This list is the honest record of
# where a node declaration does not tell the truth; the guard in
# tests/unit/test_hir_expr_position_authority.py fails if an ``Any``-typed
# field is neither declared here nor in its non-expression whitelist, so it
# cannot silently grow.
_EXPR_FIELDS_ANNOTATED_ANY = {
    # List[Any]: each item is a HirExpr, or a bare [lo, hi] pair for a range
    # subscript (``a(1:2)`` -> ``indices=[[lo, hi]]``), or None.
    'HirArrayRef': ('indices',),
    # The SAME shape, for the same reason: ``arr(i)(s:e)`` and the
    # element-substring section ``w(:,:)(1:2)`` carry the element subscripts
    # here, and a range subscript is a nested list/tuple rather than a
    # HirExpr.  ``HirSubstringRef.indices`` used to be annotated
    # ``List[HirExpr]``, which was enough to be reflected — and was a lie
    # about what it holds.  Correcting the annotation therefore has to
    # declare the position here, or it silently leaves every walker.
    'HirSubstringRef': ('indices',),
    'HirMemberAccess': ('indices',),
    # Any: assigned the converted expression by ast_to_hir (unit and
    # internal_file are normally plain values — the accessor below tests the
    # VALUE, not the name, exactly as the flat tuple's comment always said).
    'HirIoStmt': ('unit', 'internal_file', 'rec'),
    'HirStructureMember': ('length_expr', 'initial_value'),
    'HirEquivMember': ('substr_start', 'substr_end'),
}

# --- fields whose annotation names a WRAPPER class rather than HirExpr ---
#
# ``HirAllocate.allocations`` is ``List[HirAllocation]``: the expression is
# one level further in, so a walker must descend through the wrapper.  These
# edges are invisible to ``'HirExpr' in annotation`` and are why the wrapper
# classes need their own entries in the map below.
_EXPR_WRAPPER_FIELDS = {
    'HirAllocate': ('allocations',),
    'HirDataStmt': ('pairs',),
    'HirCall': ('args',),
    # HirFunctionCall.args too: an expression-form call holds its arguments in
    # the same HirCallArg wrappers, and omitting this edge made a call's
    # arguments invisible (caught by
    # test_a_call_name_is_not_collected_as_a_variable).
    'HirFunctionCall': ('args',),
    'HirSelectCase': ('cases',),
    'HirCase': ('selectors',),
    'HirForall': ('indices',),
    'HirSymbol': ('dimensions',),
    'HirUnit': ('params',),
}


def _build_expr_attrs_by_class() -> Dict[type, Tuple[str, ...]]:
    """``{class: (expression field names)}`` — the class-keyed authority.

    Reflected from the annotations (the three uniform HirExpr shapes) plus
    the two explicit tables above for the positions the annotations cannot
    express.  Built once at import; ``source_loc`` is excluded (it is
    diagnostic metadata, never an expression).
    """
    import dataclasses as _dataclasses
    import inspect as _inspect
    import typing as _typing

    out: Dict[type, Tuple[str, ...]] = {}
    for _name, _obj in list(globals().items()):
        if not (_inspect.isclass(_obj) and _dataclasses.is_dataclass(_obj)
                and getattr(_obj, '__module__', '') == __name__):
            continue
        try:
            _hints = _typing.get_type_hints(_obj)
        except Exception as _exc:  # pragma: no cover
            # Must not be swallowed: a node whose annotations do not resolve
            # silently loses every expression position it holds, which is the
            # exact failure this authority exists to prevent.  (This is how
            # the first version of this map came out with 6 of 34 classes:
            # it ran before the later node classes were defined, and the
            # broad except turned "not defined yet" into "no expressions".)
            raise AssertionError(
                f"{_name}: cannot resolve annotations, so its expression "
                f"positions are unknown: {_exc}") from _exc
        _fields = {n for n, t in _hints.items()
                   if any(s in str(t) for s in _EXPR_ANNOTATION_SHAPES)
                   and n != 'source_loc'}
        _fields.update(_EXPR_FIELDS_ANNOTATED_ANY.get(_name, ()))
        _fields.update(_EXPR_WRAPPER_FIELDS.get(_name, ()))
        # Only keep names that are real fields, so a typo here is loud at
        # import rather than silently never matching.
        _real = {f.name for f in _dataclasses.fields(_obj)}
        _stale = _fields - _real
        if _stale:  # pragma: no cover - guarded by the authority test
            raise AssertionError(
                f"{_name}: expression authority names fields that do not "
                f"exist: {sorted(_stale)}")
        if _fields:
            out[_obj] = tuple(sorted(_fields))
    return out


HIR_EXPR_ATTRS_BY_CLASS: Dict[type, Tuple[str, ...]] = {}


def hir_expr_positions(node: Any) -> List[Any]:
    """Return every expression VALUE held directly by *node*.

    Reads ``HIR_EXPR_ATTRS_BY_CLASS``, so it asks about *this* node's class
    rather than probing a name that may belong to a different class.

    The VALUE's type decides what is an expression — a plain ``str``/``int``/
    ``float``/``None`` is not one (``HirIoStmt.rec`` is normally an int record
    number and ``io_list`` items are often strings), and a nested bare list is
    a range pair (``a(1:2)`` -> ``[[lo, hi]]``) whose elements are the
    expressions.  This is the rule the flat tuple's own comment stated; it was
    implemented in one walker out of six.
    """
    out: List[Any] = []
    for attr in HIR_EXPR_ATTRS_BY_CLASS.get(type(node), ()):
        _collect_expr_value(getattr(node, attr, None), out)
    return out


def hir_declaration_exprs(node: Any) -> List[Any]:
    """Every expression a declaration introduces through its SYMBOLS.

    A ``HirDeclaration`` holds ``variables: List[HirSymbol]``, and that field
    is a documented WRAPPER (``tests/unit/test_hir_child_attr_completeness``:
    "declarations, walked separately") — so ``hir_expr_positions`` does not
    return anything from it, and a walker that recurses only through that
    function never sees what the symbols hold.  But a symbol's own entry in
    the class-keyed authority names two positions, ``dimensions`` and
    ``init_value``, and both are real EXPRESSION positions: a call written in
    a variable's initializer (``class(t) :: v = f(x)``) is a call SITE, and
    its actuals must be classified like any other call's.

    Measured (gap_dg_associate_75): the initializer's call to a procedure with
    a ``class(t)`` dummy reached lowering with NO ABI class, so the call site
    emitted ``f2c_arg(phi)`` — the object's address — where the callee binds
    the two-word descriptor and read its ``data`` word through a non-descriptor
    (SIGSEGV).  ``call_counts`` had the mirrored gap, so such a callee's
    declaration was sized one slot short by the same walk.

    One function, so the two walkers cannot disagree about which expressions a
    declaration owns — the rule ``src/AGENTS.md`` §8 states for every fact
    several passes need.
    """
    out: List[Any] = []
    for sym in getattr(node, 'variables', None) or []:
        if isinstance(sym, HirSymbol):
            out.extend(hir_expr_positions(sym))
    return out


def _collect_expr_value(val: Any, out: List[Any]) -> None:
    """Append the expression values inside *val* to *out* (see above)."""
    if val is None or isinstance(val, (str, int, float, bool, bytes)):
        return
    if isinstance(val, (list, tuple)):
        for item in val:
            if isinstance(item, (list, tuple)):
                for sub in item:  # a range pair: [lo, hi]
                    if sub is not None and not isinstance(
                            sub, (str, int, float, bool, bytes)):
                        out.append(sub)
            elif item is not None and not isinstance(
                    item, (str, int, float, bool, bytes)):
                out.append(item)
        return
    out.append(val)


# ── Statement-body attributes: the authority for "which HIR attributes hold
# a nested body" ─────────────────────────────────────────────────────────
#
# The sibling of HIR_EXPR_CHILD_ATTRS above, for the constructs that nest
# STATEMENTS rather than expressions.  A walker that recurses through a unit
# must descend through every one of these or it silently does not see the
# statements inside that construct.
#
# This list used to live in ``src/passes/hir_utils.py`` and be read by two
# passes while EIGHT others hand-wrote their own four-name version.  The
# measured consequence (round-21 audit, round-20 findings H-1..H-6): a CALL
# inside an ELSEWHERE branch is neither classified nor counted, so it emits
# no hidden CHARACTER length slot AND contributes nothing to its callee's
# declared slot count — while the same call one construct away does both:
#
#     WHERE (a > 1.0)
#        a = 0.0
#     ELSEWHERE
#        a = FF(C, I)      ! no declaration for ff, and no length slot
#     END WHERE
#
# and CHARACTER→Hollerith conversion, operator-overload resolution, ASSIGN
# tracking and alternate-return return types were each blind to the same
# branches.  The fix is not "add three names to eight lists": the list is
# defined once here and every walker reads it, with the source scan in
# tests/unit/test_hir_body_attr_authority.py failing any pass that spells
# its own.
#
# ``default_body`` and ``elsewhere`` are separate entries from ``body``
# because they are DIFFERENT attributes on different classes: HirSelectCase
# holds ``cases`` + ``default_body``, HirWhere holds ``body`` + ``elsewhere``
# (a list of HirElsewhere, each with its own ``body``).  A walker that reads
# a name that is not on the node simply gets None and moves on, so a missing
# entry is invisible; a STALE entry is worse, because it makes the
# completeness check pass for the wrong reason (three such names had
# accumulated here: 'elseif_bodies', 'elsewhere_body', 'where_body').
CONSTRUCT_BODY_ATTRS = ('body', 'then_body', 'else_body', 'else_if_blocks',
                        'cases', 'branches', 'default_body', 'elsewhere')


@dataclass
class HirIoStmt(HirStmt):
    """I/O statement (READ, WRITE, PRINT, OPEN, CLOSE, etc.).

    All specifiers are resolved to their final values.
    """
    io_type: str = ""  # "READ", "WRITE", "PRINT", "OPEN", "CLOSE", etc.
    unit: Any = None                     # resolved unit number
    fmt: str = ""                        # format string, variable name, or "*"
    fmt_label: int = 0                   # FORMAT label reference
    fmt_expr: Optional[HirExpr] = None   # FunctionCall as format (e.g. dynfmt(i))
    rec: Any = None                      # direct-access record number
    # POS= is a scalar-int-expr (F2018 R1209): a literal (int), a bare variable
    # name (str), or a full expression — array element / component ``r%ipos``
    # (HirExpr).  One field, three shapes (same contract as ``rec``/``iostat_var``).
    pos: Any = None                      # stream position (POS=; None = not specified)
    io_list: List[Optional[HirExpr]] = field(default_factory=list)
    internal_file: Any = None            # CHARACTER variable for internal I/O
    # ── OPEN/CLOSE specifiers ──
    file: str = ""  # string literal filename (with Fortran quotes preserved)
    file_expr: Optional[HirExpr] = None  # character expression for FILE=
    status: str = ""  # STATUS= string literal (e.g. 'DELETE', 'KEEP')
    status_expr: Optional[HirExpr] = None  # character expression for STATUS=
    access: str = ""
    access_expr: Optional[HirExpr] = None  # character expression for ACCESS=
    form: str = ""
    form_expr: Optional[HirExpr] = None  # character expression for FORM=
    recl: Any = None
    action: str = ""
    action_expr: Optional[HirExpr] = None  # character expression for ACTION=
    position: str = ""
    position_expr: Optional[HirExpr] = None  # character expression for POSITION=
    delim: str = ""
    delim_expr: Optional[HirExpr] = None  # character expression for DELIM=
    # OPEN(SIGN=) — 'PLUS', 'SUPPRESS' or the processor default (F2018
    # 12.5.6.8).  Like the other char-expr specifiers it is a literal/expr
    # split; the value reaches the runtime on the OPEN call.
    sign: str = ""
    sign_expr: Optional[HirExpr] = None  # character expression for SIGN=
    # DECIMAL= (F2018 R1215): 'POINT' or 'COMMA', the decimal separator and
    # hence the value separator a list-directed READ accepts.
    decimal: str = ""
    decimal_expr: Optional[HirExpr] = None  # character expression for DECIMAL=
    pad: str = ""
    pad_expr: Optional[HirExpr] = None  # character expression for PAD=
    blank: str = ""
    blank_expr: Optional[HirExpr] = None  # character expression for BLANK=
    # ── Error handling ──
    err_label: int = 0
    end_label: int = 0
    iostat_var: Any = ""
    # IOMSG= (F2018 12.11.6): the default-CHARACTER variable the statement
    # defines to the message of the error condition it met.  One field, two
    # shapes (bare name or designator), the same contract as ``iostat_var``.
    iomsg_var: Any = ""
    # ── INQUIRE-specific specifiers (propagated from IoStatement) ──
    exist_var: Any = None
    opened_var: Any = None
    named_var: Any = None
    number_var: Any = None
    recl_var: Any = None
    nextrec_var: Any = None
    name_var: Any = None
    sequential_var: Any = None
    direct_var: Any = None
    access_var: Any = None
    blank_var: Any = None
    formatted_var: Any = None
    form_var: Any = None
    # POS= and SIZE= are INQUIRE QUERIES (INTEGER outputs).  They are NOT
    # ``pos`` above, which is the READ/WRITE stream-position INPUT — one name
    # must not mean an input in one statement and an output in another
    # (round-24 audit, F-8).
    pos_var: Any = None
    size_var: Any = None
    # Round-25 audit, F4: the four CHARACTER-valued INQUIRE queries.  They
    # must be separate fields from the OPEN specifiers of the same name
    # (``action``/``delim``/``pad`` live on HirIoStmt for OPEN as the INPUT
    # side); these are the INQUIRE OUTPUT targets.
    action_var: Any = None
    position_var: Any = None
    delim_var: Any = None
    pad_var: Any = None
    unformatted_var: Any = None
    stream_var: Any = None
    #: IOLENGTH= — the INTEGER variable the statement's own output-item-list
    #: length is stored in (F2018 R1216).  ``io_list`` carries that list.
    iolength_var: Any = None
    # ── OPEN specifiers ──
    newunit: str = ""
    # ── ADVANCE (non-advancing I/O) ──
    advance: str = ""
    # Non-advancing input: EOR= label and SIZE= output (F2018 R1213).
    eor_label: int = 0
    size_out_var: Any = ""
    # ── NAMELIST ──
    nml_group: str = ""
    namelist_vars: List[str] = field(default_factory=list)


@dataclass
class HirFormat(HirStmt):
    """FORMAT statement (lowered to runtime format string)."""
    label: int = 0  # FORMAT label (used as key)
    format_string: str = ""  # the format specification
    runtime_fmt: str = ""    # C++ runtime format string (after lowering)
    string_lits: Optional[List[str]] = None  # raw string literals from lexer (for FMT_PAD)


@dataclass
class HirDataStmt(HirStmt):
    """DATA statement."""
    pairs: List[HirDataPair] = field(default_factory=list)


@dataclass
class HirDataPair:
    """A single variable-initializer pair from DATA."""
    target: str = ""       # variable name
    target_offset: int = 0 # byte offset (for array elements)
    #: The target as a DESIGNATOR, when it is not a plain variable name — a
    #: structure component (``data a%p / i /``, F2018 R765).  The string
    #: ``target`` cannot carry one: the designator needs its own resolved
    #: type (a pointer component associates, a plain one is assigned), which
    #: only the expression node has.
    target_designator: Optional[HirExpr] = None
    target_substr_lo: Optional[HirExpr] = None  # substring low bound (for s4(lo:hi))
    target_substr_hi: Optional[HirExpr] = None  # substring high bound
    #: The bounds above are a CHARACTER SUBSTRING WINDOW (``s(lo:hi)`` /
    #: ``a(i)(lo:hi)``) rather than an ARRAY SECTION's index range
    #: (``a(lo:hi)``).  The two spell identically and mean different
    #: statements — a window is one value written into bytes, a section is one
    #: value per selected ELEMENT (F2018 9.5.3.3) — so the distinction is
    #: carried from the designator that produced them.
    target_substr_is_window: bool = False
    value: Optional[HirExpr] = None
    array_values: List[HirExpr] = field(default_factory=list)  # for array init


@dataclass
class HirCrayPointerPair:
    """A single Cray pointer pair: POINTER (pointer, pointee(dims))."""
    pointer_name: str = ""
    pointee_name: str = ""
    pointee_dims: list = field(default_factory=list)  # raw dimension list


@dataclass
class HirCrayPointerStmt(HirStmt):
    """Cray pointer statement: POINTER (ptr, arr(d)) [, ...]."""
    pairs: List[HirCrayPointerPair] = field(default_factory=list)


@dataclass
class HirEquivMember:
    """A single variable in an EQUIVALENCE group."""
    name: str = ""              # variable name (lowercased)
    indices: list = field(default_factory=list)  # array indices (raw strings for now)
    offset: int = 0             # byte offset within the group
    substr_start: Any = None   # substring start (dict like {"__type__":"Literal","value":1}) or None
    substr_end: Any = None     # substring end or None


@dataclass
class HirEquivStmt(HirStmt):
    """EQUIVALENCE statement — one or more groups of aliased variables."""
    groups: List[List[HirEquivMember]] = field(default_factory=list)


@dataclass
class HirAllocate(HirStmt):
    """ALLOCATE statement.

    ``source`` / ``mold`` carry the R928 alloc-opts of the same name; like
    ``stat_var`` they are statement-level, because the alloc-opt-list is a
    sibling of the allocation list (F2018 R927).  ``source`` supplies the
    allocation object's shape and its initial VALUES; ``mold`` supplies the
    shape (and type parameters) only.  Either way the shape is what the option
    contributes, so the two are the same statement with and without the copy.
    """
    allocations: List[HirAllocation] = field(default_factory=list)
    stat_var: str = ""
    source: Optional[HirExpr] = None
    mold: Optional[HirExpr] = None
    errmsg: Optional[HirExpr] = None


@dataclass
class HirAllocation:
    """A single allocation target.

    ``target`` (optional) is the lowered expression the allocation applies
    to — needed when the allocated object is not a bare name but a member
    chain such as ``eig_params(1)%eigen_val`` (ALLOCATE of a derived-type
    member array).  ``name`` remains the historical bare-name form.

    ``char_len`` (optional) carries the type-spec length of
    ``ALLOCATE(CHARACTER(LEN=expr) :: var)`` — the allocated CHARACTER
    length of a deferred-length allocatable string.  Lowering emits it as
    the ``resize`` argument (the array-shape analogue for characters).
    """
    name: str = ""
    shape: List[Optional[HirExpr]] = field(default_factory=list)
    target: Optional[HirExpr] = None
    char_len: Optional[HirExpr] = None
    #: The ALLOCATE's type-spec name (``allocate(t3 :: x)``), which is the
    #: DYNAMIC type the object is allocated with (F2018 9.7.1.2).  Empty for
    #: no spec and for ``class(...)``, whose dynamic type is the target's own
    #: run-time fact.
    alloc_type: str = ""


@dataclass
class HirDeallocate(HirStmt):
    """DEALLOCATE statement.

    ``names`` keeps the historical flat-name form (``arr`` / ``v%data``);
    ``targets`` aligns element-wise and carries the full lowered target
    expression when the deallocation object is a member chain with an outer
    subscript (``P(1)%A`` → HirMemberAccess) — the analogue of
    ``HirAllocation.target``.  Lowering releases the target expression when
    present, else the flat name.
    """
    names: List[str] = field(default_factory=list)
    targets: List[Optional[HirExpr]] = field(default_factory=list)
    stat_var: str = ""
    errmsg: Optional[HirExpr] = None


@dataclass
class HirWhere(HirStmt):
    """WHERE construct."""
    mask: Optional[HirExpr] = None
    body: List[HirStmt] = field(default_factory=list)
    elsewhere: List[HirElsewhere] = field(default_factory=list)


@dataclass
class HirElsewhere(HirStmt):
    """ELSEWHERE branch."""
    mask: Optional[HirExpr] = None
    body: List[HirStmt] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# FORALL construct
# ═══════════════════════════════════════════════════════════════════

@dataclass
class HirForallIndex:
    """A single FORALL index: var, start, end, step."""
    var: str = ""
    start: Optional[HirExpr] = None
    end: Optional[HirExpr] = None
    step: Optional[HirExpr] = None


@dataclass
class HirForall(HirStmt):
    """FORALL construct."""
    indices: List[HirForallIndex] = field(default_factory=list)
    mask: Optional[HirExpr] = None
    body: List[HirStmt] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# F90 POINTER assignment / NULLIFY
# ═══════════════════════════════════════════════════════════════════

@dataclass
class HirPointerAssignment(HirStmt):
    """F90 pointer assignment: pointer => target"""
    pointer_name: str = ""
    target: Optional[HirExpr] = None
    is_array: bool = False          # True if pointer is an array pointer
    array_bounds: List[Optional[HirExpr]] = field(default_factory=list)  # lo,hi for array sections; None = open end
    # ``u(0:) => target`` — F2018 9.7.1.1: a pointer-assignment-stmt MAY
    # state the pointer's own lower bound.  ``None`` means none was written,
    # so the bound is the target's (or 1 for a section).
    pointer_lower_bound: Optional[Any] = None
    # ``obj%comp => target`` — F2018 R1033 pointer-assignment-stmt's
    # data-ref form.  ``pointer_name`` (a bare name) cannot spell it, and
    # leaving it empty made the statement vanish: test-drive's
    # ``self%collect => collect`` never assigned, so every testsuite's
    # entry point stayed null.  When set, this IS the assignment's target
    # and ``pointer_name`` is unused.
    pointer_target: Optional[HirExpr] = None


@dataclass
class HirNullify(HirStmt):
    """NULLIFY statement.

    ``targets`` are the pointer-object DESIGNATORS (HIR expressions), one per
    element of the statement's list — a bare variable (``p``) or a
    structure-component / subscripted data-ref (``h%q``, ``x%arr(i)%p``).
    """
    targets: List[HirExpr] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# Expressions (fully typed)
# ═══════════════════════════════════════════════════════════════════

@dataclass
class HirExpr:
    """Base class for HIR expressions.

    ``cpp_type`` is the expression's **Fortran semantic type** (kind / width /
    array-ness), filled by ``ExprTypeResolutionPass`` before the pre-lowering
    gate and enforced non-None by H008 (audit 3.5 / H008 plan §3).  It holds
    the *semantic* type only — emission-form decisions (COMMON ``common_ref``
    wrapping, Cray-pointee dereference, hidden length parameters, ``f2c_r8``
    vs ``f2c_r8`` ABI width) are lowering/ABI concerns and are NOT encoded
    here.  Exception: a HOLLERITH literal's *target* type (REAL*8 etc.) is
    written by char_to_hollerith / hollerith_resolve_pass in Phase 4,
    overwriting the default-integer semantic type set at the gate.
    """
    cpp_type: Optional[CppType] = None
    source_loc: Any = None  # SourceLocation for diagnostics / source mapping
    # The source wrote this primary inside parentheses: ``(x)`` denotes an
    # EXPRESSION, not the designator it encloses (F2018 9.4.2), so it has a
    # value but no variable identity — it is not a whole array and is not
    # definable.  Recorded by the parser (the only layer that sees the
    # parentheses) and consumed by the shape inquiries, whose answer for a
    # non-whole-array is 1..extent (16.9.109).
    parenthesized: bool = False


@dataclass
class HirLiteral(HirExpr):
    """A literal constant."""
    value: Any = None       # int, float, str, complex tuple
    lit_type: str = ""      # "INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER"
    kind: int = 0           # Fortran KIND type-param suffix (``2_8`` → 8); 0 = default
    # The kind suffix's NAME when the parsing unit could not resolve it to a
    # value (a USE-imported PARAMETER).  ``kind`` stays 0 in that case; the
    # type-resolution pass, which has the symbol table, resolves this and
    # sets ``cpp_type`` from it.
    kind_name: str = ""
    # True for a BOZ literal constant (``z'FF'`` / ``o'77'`` / ``b'101'``),
    # which F2018 7.4.6 gives no type: its meaning is the BIT STRING it
    # spells, decided by the context that consumes it (an actual of a
    # conversion intrinsic transfers the bits, F2018 16.9.72/16.9.163;
    # anywhere else it is the integer value).
    boz: bool = False


@dataclass
class HirVariable(HirExpr):
    """Reference to a named variable.

    ``via_assoc`` names the ASSOCIATE construct's associate name this
    reference was written through, when it was (empty for every ordinary
    reference).  F2018 11.1.3.2: the associate name is associated with the
    selector and does NOT have the ALLOCATABLE attribute, whatever the
    selector has — so a statement whose TARGET is reached this way is a
    CONFORMING assignment, not the re-establishing one 10.2.1.3 describes
    for an allocatable variable.  The fact is recorded here because this
    bridge is the only layer that still knows it: it flattens the construct
    by rewriting the name to the selector, after which the reference and the
    selector are the same ``HirVariable`` and the symbol table answers with
    the SELECTOR's (allocatable) attributes.
    """
    name: str = ""
    via_assoc: str = ""


@dataclass
class HirArrayRef(HirExpr):
    """Array element reference: A(i, j).

    ``indices`` holds one entry per subscript.  An entry is deliberately not
    always a ``HirExpr``: a scalar subscript is one, while a range subscript
    (``a(1:2, 3)``) is a ``[lo, hi]`` pair whose ends may be ``None`` for an
    open bound (``a(scalar, :)``).  Lowering tells the two apart with
    ``isinstance(i, (list, tuple))``, and an entry can also be ``None`` when
    its subtree failed to convert.  Heterogeneous by design.
    """
    name: str = ""
    indices: List[Any] = field(default_factory=list)


@dataclass
class HirSubstringRef(HirExpr):
    """Substring reference: S(start:end) or arr(i)(start:end)."""
    name: str = ""
    start: Optional[HirExpr] = None
    end: Optional[HirExpr] = None
    step: Optional[HirExpr] = None   # stride for array section slices
    # Array indices for ``arr(i)(start:end)``.  ``Any``, exactly as
    # ``HirArrayRef.indices``: a RANGE subscript is a nested ``list``/``tuple``
    # of bounds, not a ``HirExpr``, and the section paths read it as such
    # (``isinstance(ix, (list, tuple))``).
    indices: List[Any] = field(default_factory=list)
    target: Optional[HirExpr] = None  # member chain for arr(i)%member(start:end)
    # True when ``target`` is a scalar POINTER/ALLOCATABLE descriptor, so the
    # member this section slices is reached THROUGH the descriptor
    # (``e%arr(1:3)`` → ``e->arr({1, 3})``).  Same flag, same producer and
    # same reason as ``HirMemberAccess.via_pointer`` — the section path is a
    # separate lowering function, so it needs the fact stated on its own
    # node rather than re-derived there.
    via_pointer: bool = False
    # True when a subscript in ``indices`` is a RANGE, i.e. the reference is
    # an ARRAY SECTION whose elements are then substring-designated
    # (``s(:)(1:1)`` — F2018 R918: ``array-section IS data-ref
    # [ ( substring-range ) ]``).  Its result is an ARRAY of CHARACTER, not
    # one element's substring.  Recorded by ExprTypeResolutionPass from the
    # form it typed, so the lowering reads one flag instead of re-deciding
    # what the same subscripts mean.
    elem_substr_section: bool = False


@dataclass
class HirBinaryOp(HirExpr):
    """Binary operation: left OP right."""
    op: str = ""  # "+", "-", "*", "/", "**", "//", ".EQ.", etc.
    left: Optional[HirExpr] = None
    right: Optional[HirExpr] = None


@dataclass
class HirUnaryOp(HirExpr):
    """Unary operation: OP operand."""
    op: str = ""  # "-", ".NOT."
    operand: Optional[HirExpr] = None


@dataclass
class HirFunctionCall(HirExpr):
    """Function call: F(args)."""
    name: str = ""
    args: List[HirCallArg] = field(default_factory=list)
    is_intrinsic: bool = False
    cpp_intrinsic_name: str = ""  # C++ name if intrinsic
    # Fortran keyword arguments of an EXPRESSION-form call — a function
    # reference written ``f(dummy=value)`` (F2018 R1520) — as
    # ``(dummy_name_lower, arg_index)`` pairs indexed into ``args``.  The
    # statement form carries the same field on ``HirCall``; both are resolved
    # against the callee's dummy names by the one association authority
    # (``src/hir/keyword_args.py``), which is what the generic matcher and the
    # lowering each consult.
    keyword_args: List[Any] = field(default_factory=list)
    # Set by GenericInterfaceResolvePass when this reference SPELLS a generic
    # interface that is visible to its unit, but at least one actual's type
    # could not be determined — so the pass could neither match a specific nor
    # prove none is applicable, and abstained.  The verdict rides on the node
    # because it is that pass's own finding and the only honest record of it:
    # a later consumer reading the visible-interface map itself would see the
    # same name still in scope and mistake "abstained" for "never considered".
    # The type authority (ExprTypeResolutionPass) reads the flag to leave such
    # a reference untyped, so the H008 gate reports it — if the same name is
    # ALSO a derived type, typing it as the structure constructor would be a
    # wrong answer the gate cannot see (the reference denotes the generic,
    # whose target this build cannot determine).
    generic_undetermined: bool = False
    # The module DEFINING the specific this reference was resolved to through
    # a generic interface — set by the same pass that rewrote ``name``, for
    # the reason ``HirCall.module_owner`` states (F2018 R1507).
    module_owner: str = ""


@dataclass
class HirMemberAccess(HirExpr):
    """Derived type member access: obj%member.

    ``indices`` (optional) holds array subscripts applied to the member
    itself: ``obj%member(i, j)`` (an ALLOCATABLE/POINTER array member or a
    fixed-size array member).  Semantically the member is indexed after the
    access chain resolves — ``arr(i)%member(j)`` lowers to
    ``arr(i).member(j)``.
    """
    target: Optional[HirExpr] = None
    member: str = ""
    # Same mixed scalar-or-range shape as HirArrayRef.indices (see there).
    indices: List[Any] = field(default_factory=list)
    # True when ``target`` is a scalar POINTER/ALLOCATABLE descriptor, so the
    # member is reached THROUGH the descriptor (``error%stat`` → ``error->stat``
    # against ``f2c::scalar_ptr<error_type>``).  Recorded by
    # ExprTypeResolutionPass, which is the layer that has the HIR target and
    # the symbol table together; the lowering side reads the flag instead of
    # judging the lowered expression's rendered text.
    via_pointer: bool = False
    # True when ``target`` is an ARRAY of derived type and ``member`` is a
    # scalar component, so the reference is a whole-array PART REFERENCE
    # (F2018 9.7.2): ``a%c`` of ``type(t), dimension(2) :: a`` denotes the
    # ARRAY [a(1)%c, a(2)%c], not a member of the container.  Recorded by
    # ExprTypeResolutionPass beside ``via_pointer`` and for the same reason
    # (invariant 7: the flag rides with the node that carries the span), so
    # the lowering reads one answer instead of re-deriving the shape.
    part_ref_of_array: bool = False
    # The EXTENDS chain the member was found through, outermost first, when
    # it is an INHERITED component (F2018 7.5.1: a child object contains the
    # parent component).  Empty for a component of the declared type itself.
    # Recorded by ExprTypeResolutionPass — the layer holding the struct table
    # — so the lowering spells the same chain the type says
    # (``child.parent.<member>``) instead of re-deriving it.
    inherited_chain: List[str] = field(default_factory=list)
    # For a SUBSCRIPTED part reference (``a%c(i)`` of an array ``a``): True
    # when a single subscript belongs to the COMPONENT's own axis rather than
    # the base's.  F2018 9.7.2 orders the part-ref's dimensions as the
    # component's first, then the base's, so an ARRAY component consumes the
    # subscript itself (``a%field(2)`` of a rank-1 base is the rank-1 array
    # [a(1)%field(2), a(2)%field(2)]) while a SCALAR component leaves it to
    # the base (``a%c(2)`` is ``a(2)%c``).  Recorded beside
    # ``part_ref_of_array`` by the same pass, from the component's declared
    # type — the lowering must not re-answer it.
    part_ref_subscript_in_component: bool = False
    #: The ACTUAL's own dynamic-type tag when this node is a PARENT
    #: PROJECTION built for a passed-object slot (an INHERITED type-bound
    #: binding, ``expr_hir._bound_call_expr``).  F2018 15.5.2.4 associates the
    #: dummy with the WHOLE actual, so its dynamic type is the child's while
    #: the address this node denotes is the parent part — the two facts the
    #: ABI wrapper needs separately, and only the lowering that built the
    #: chain knows both.
    parent_view_tag: Optional[str] = None
    # The procedure this reference calls when the member is a GENERIC
    # type-bound binding (``o%gen(x)`` with ``GENERIC :: gen => s1, s2``):
    # the specific whose dummies match the ACTUALS, selected once by
    # ExprTypeResolutionPass (``src/hir/bindings.py``) so the lowering cannot
    # resolve it to a different one.  Empty for a non-generic binding, whose
    # own ``target`` already names the procedure.
    bound_target: str = ""
    # The reached binding's NOPASS attribute (F2018 R446/R447), recorded
    # beside ``bound_target`` by the same pass from the same binding.  It
    # decides whether the reference emits a passed-object argument at all, so
    # a consumer counting this reference's ABI slots must read it rather than
    # assume one — an unconditional slot miscounts every NOPASS binding.
    bound_nopass: bool = False
    # Fortran keyword arguments of a TYPE-BOUND reference written in its
    # expression spelling (``y = o%gen(dummy=value)``, F2018 R1031/R1033 —
    # the same reference ``call o%gen(dummy=value)`` writes as a statement):
    # ``(dummy_name_lower, actual_index)`` pairs indexing ``indices``.  Empty
    # for a data-member subscript, which has no association to carry.
    keyword_args: List[Any] = field(default_factory=list)
    # True when the source wrote a SUBSCRIPT LIST after the member — the
    # parser's ``MemberArrayRef`` shape, which is produced for both
    # ``o%arr(i)`` and ``o%p(a)``.  It is the ONE fact that tells a REFERENCE
    # to a procedure-pointer component (``o%p(a)`` — a call, F2018 R1521)
    # from a bare DESIGNATOR of it (``p => o%p`` — the pointer VALUE).  The
    # two lower differently and neither spelling survives in ``indices``
    # alone: a zero-argument call writes an EMPTY list, exactly like a bare
    # reference.
    has_subscript: bool = False
    # The member's DECLARED CppType — the object the struct actually holds —
    # as opposed to ``HirExpr.cpp_type``, which for a scalar POINTER/
    # ALLOCATABLE member is the POINTEE (``_member_value_type``), because
    # Fortran spells the reference for the value.  Recorded by
    # ExprTypeResolutionPass beside ``via_pointer`` (same authority, same
    # reason: the CONSUMER of an actual argument must know whether the object
    # crossing the ABI is a descriptor, and the lowered expression's text
    # cannot be judged).  None until the type pass has run.
    declared_cpp_type: Optional[CppType] = None


@dataclass
class HirImpliedDo(HirExpr):
    """Implied-DO: (expr_list, var=start, end, step)."""
    body: List[Optional[HirExpr]] = field(default_factory=list)
    var: str = ""
    start: Optional[HirExpr] = None
    end: Optional[HirExpr] = None
    step: Optional[HirExpr] = None


@dataclass
class HirArrayConstructor(HirExpr):
    """Array constructor: (/ val1, val2, ... /) or [val1, val2, ...]."""
    elements: List[Optional[HirExpr]] = field(default_factory=list)
    # F2018 R770 ``[type-spec ::] ac-value-list``: the stated ELEMENT type,
    # already mapped to CppType by the same type-mapping authority every
    # declaration uses.  None when the constructor states no type-spec, in
    # which case the element type is the values' own (F2018 7.4.4.2).
    type_spec: Optional[Any] = None
    # The stated spec's CHARACTER LENGTH, as the expression the source wrote
    # (``character(len=ii)``).  The declared type parameters are evaluated at
    # execution (F2018 7.4.4.2 reads the spec's own parameters), so a length
    # that is not a literal is a runtime value the element TYPE alone cannot
    # carry — ``fstring_dyn`` says "some runtime width", this says WHICH.
    # None when the spec states no length, or states a literal (the type has
    # it) — never a guessed value.
    type_spec_len: Optional[Any] = None


# ── The two ``proc-component-init`` forms (F2018 R742) ──────────────
#
# A procedure-pointer component's default initializer is written ``=> X``,
# where X is either the ``null()`` intrinsic (a null-init) or a bare
# procedure-name.  Classifying which of the two a declaration spells is a
# question about FORTRAN semantics answered from HIR node shapes, so it is
# asked and answered HERE, in the layer that owns those shapes, and the
# answer travels onward as plain data (a bool and a str).
#
# It is not a question ``src/cpp_ir`` may ask: its emitter and type mapper
# must contain no Fortran knowledge and must not reference HIR nodes
# (AGENTS.md §0, the IR layer-separation table).  Naming these shapes as the
# C++ side's business is how a dependency on ``src.hir`` crept into
# ``type_mapping`` in the first place.
#
# One pair of readers, never a second: the declaration's shape is decided
# once, by the producer that holds the HIR member, and consumed as data.
def is_null_init(expr: Optional[HirExpr]) -> bool:
    """Whether *expr* is the ``null()`` null-init of a component default.

    Read from the *call* to the NULL intrinsic — the only spelling Fortran
    gives a disassociated pointer.
    """
    return isinstance(expr, HirFunctionCall) and \
        (expr.name or "").lower() == "null"


def proc_init_name(expr: Optional[HirExpr]) -> str:
    """The (lower-case) procedure a component default initializer NAMES.

    The bare ``procedure-name`` spelling (``=> proc``).  Anything else — an
    unresolved or malformed initializer — yields ``""`` rather than a guess,
    so the caller leaves the component with no initializer instead of one
    naming something arbitrary.
    """
    if not isinstance(expr, HirVariable):
        return ""
    return (expr.name or "").lower()


# Built at the END of the module, after every node class exists: the
# annotations are strings under ``from __future__ import annotations``, so
# resolving them is only possible once the module body has finished.  An
# earlier build site silently produced a 6-class map (round-24; the guard in
# tests/unit/test_hir_expr_position_authority.py pins the class count).
HIR_EXPR_ATTRS_BY_CLASS = _build_expr_attrs_by_class()


def expr_referenced_names(expr: Any) -> Set[str]:
    """Every VARIABLE name *expr* references (lowercase), as one walk.

    Used where a name must be resolved in a scope that is not the current
    one — a length specifier is written in the CALLEE's scope but evaluated
    at the CALL SITE, so "which of the callee's own entities does it name?"
    is a question about the expression alone.  The walk descends through
    ``hir_expr_positions`` (the class-keyed authority), so it reaches every
    position a node owns instead of probing a flat list of attribute names:
    a name in a subscript, a substring bound or a member chain counts exactly
    as much as one at the top.

    A CALL's name is NOT a variable reference and is excluded — it denotes a
    procedure, and resolving it as data is the confusion this function
    exists to avoid.
    """
    out: Set[str] = set()
    seen: Set[int] = set()

    def _walk(n: Any) -> None:
        if n is None or id(n) in seen:
            return
        if isinstance(n, (str, int, float, bool)):
            return
        seen.add(id(n))
        if isinstance(n, HirVariable) and n.name:
            out.add(n.name.lower())
        elif isinstance(n, HirArrayRef) and n.name:
            out.add(n.name.lower())
        elif isinstance(n, HirSubstringRef) and n.name:
            out.add(n.name.lower())
        for _child in hir_expr_positions(n):
            _walk(_child)
        if isinstance(n, HirSymbol):
            for _child in hir_declaration_exprs(n):
                _walk(_child)

    _walk(expr)
    return out
