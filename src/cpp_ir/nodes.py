"""
C++ IR AST nodes.

This module defines the intermediate representation between the
Fortran→C++ transformer and the C++ emitter.  Each node represents
a C++ language construct that can appear in the generated output.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Union
from src.cpp_ir.cpp_types import CppType, CppFundamentalType


# ═══════════════════════════════════════════════════════════════════
# Top-level
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppStructDef:
    """A C++ struct definition for a Fortran derived type."""
    name: str = ""
    members: List['CppStructMember'] = field(default_factory=list)
    comment: str = ""


@dataclass
class CppStructMember:
    """A single field in a C++ struct."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType("f2c_integer", 4))
    array_extents: List[str] = field(default_factory=list)  # e.g. ["3"] or ["2", "3"]
    init: Optional[str] = None


@dataclass
class CppTranslationUnit:
    """A single ``.cpp`` file."""
    source_path: str = ""                # original .f path (for header comment)
    header_name: str = ""                # corresponding .h file basename
    compiler: str = "gfortran"           # Fortran compiler name (gfortran, ifort)
    includes: List[str] = field(default_factory=list)
    extern_c_blocks: List[CppExternBlock] = field(default_factory=list)
    global_vars: List[CppGlobalVar] = field(default_factory=list)
    common_blocks: List[CppCommonBlock] = field(default_factory=list)
    forward_decls: List[str] = field(default_factory=list)  # extern "C" { void f_(); }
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
class CppFunction:
    """A generated ``extern \"C\"`` function (Fortran subroutine/function)."""
    name: str = ""
    return_type: CppType = field(default_factory=lambda: CppFundamentalType("void", 0))
    params: List[CppParam] = field(default_factory=list)
    body: List[CppStatement] = field(default_factory=list)
    early_decls: List[CppStatement] = field(default_factory=list)  # emitted BEFORE void* dereference
    is_entry: bool = False               # True for ENTRY-point wrapper
    entry_shift: int = 0                 # label offset for ENTRY dispatch
    comment: str = ""                    # Fortran source signature for annotation
    is_constructor: bool = False         # True for BlockData __attribute__((constructor))


@dataclass
class CppParam:
    """A function parameter (always ``void*`` for ABI, with typed alias)."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType("void", 0))
    is_void_ptr: bool = True             # wrapped in void* for ABI
    is_assumed_char: bool = False        # character*(*): needs hidden length + fstring_view
    default_value: Optional[str] = None  # default value in function signature


# ═══════════════════════════════════════════════════════════════════
# Statements (base)
# ═══════════════════════════════════════════════════════════════════

class CppStatement:
    """Base class for all C++ statements.

    Provides ``to_dict()`` / ``from_dict()`` for uniform serialization
    across the entire CppIR node hierarchy (see architecture audit M-4).
    """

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


@dataclass
class CppVarDecl(CppStatement):
    """A variable declaration (with optional initializer)."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType("f2c_integer", 4))
    init: Optional[str] = None           # initializer expression text
    is_static: bool = False
    is_const: bool = False
    is_constexpr: bool = False
    is_extern: bool = False
    comment: str = ""                    # Fortran variable name for annotation


@dataclass
class CppExprStmt(CppStatement):
    """An expression statement (e.g. ``a = b + c;``).

    ``expr_obj`` is a typed ``CppExpression`` node rendered to C++ text.
    """
    expr_obj: 'CppExpression' = None  # type: ignore[assignment]

    def __post_init__(self):
        from src.cpp_ir.expressions import CppRawExpr
        if self.expr_obj is None:
            self.expr_obj = CppRawExpr(text="")
        elif isinstance(self.expr_obj, str):
            self.expr_obj = CppRawExpr(text=self.expr_obj)


@dataclass
class CppReturn(CppStatement):
    """``return [value];``."""
    value: str = ""


# ═══════════════════════════════════════════════════════════════════
# Control flow
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppWhile(CppStatement):
    """``while (cond) { body }``."""
    cond_obj: CppExpression = None
    body: List[CppStatement] = field(default_factory=list)

    @property
    def cond(self) -> str:
        return self.cond_obj.render(None) if self.cond_obj else ""


@dataclass
class CppFor(CppStatement):
    """``for (init; cond; incr) { body }``."""
    init: str = ""
    cond_obj: CppExpression = None
    incr: str = ""
    body: List[CppStatement] = field(default_factory=list)

    @property
    def cond(self) -> str:
        return self.cond_obj.render(None) if self.cond_obj else ""


@dataclass
class CppIf(CppStatement):
    """``if (cond) { then_body } [else { else_body }]``."""
    cond_obj: CppExpression = None
    then_body: List[CppStatement] = field(default_factory=list)
    else_body: List[CppStatement] = field(default_factory=list)

    @property
    def cond(self) -> str:
        return self.cond_obj.render(None) if self.cond_obj else ""


@dataclass
class CppGoto(CppStatement):
    """``goto label_N;``."""
    label: int = 0


@dataclass
class CppLabel(CppStatement):
    """``label_N:;`` — a label for goto targets."""
    label: int = 0


@dataclass
class CppSwitch(CppStatement):
    """``switch (expr) { case ... }``."""
    expr_obj: CppExpression = None
    cases: List[CppCase] = field(default_factory=list)

    @property
    def expr(self) -> str:
        return self.expr_obj.render(None) if self.expr_obj else ""


@dataclass
class CppCase:
    """A single ``case N:`` within a switch."""
    value: str = ""                      # case value expression
    body: List[CppStatement] = field(default_factory=list)
    is_default: bool = False


# ═══════════════════════════════════════════════════════════════════
# I/O
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppIoStmt(CppStatement):
    """Fortran I/O statement (WRITE, READ, PRINT, OPEN, CLOSE, etc.)."""
    kind: str = ""                       # "write", "read", "print", "open", "close", etc.
    args: List[str] = field(default_factory=list)  # expression text per argument


# ═══════════════════════════════════════════════════════════════════
# Global variables / COMMON blocks
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppGlobalVar:
    """A global variable declaration (extern or definition)."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType("f2c_integer", 4))
    is_extern: bool = True
    is_static: bool = False  # file-scope static (for entry shared locals)
    init: Optional[str] = None


@dataclass
class CppCommonBlock:
    """A COMMON block memory region.

    Emitted as weak storage + per-function F2C_COMMON bindings.
    Storage: ``__attribute__((weak)) char NAME_[SIZE] = {0};``
    """
    name: str = ""                       # COMMON block name (e.g., "system")
    cpp_name: str = ""                   # mangled C++ name (e.g., "system_")
    size: int = 0                        # total bytes
    members: List[CppCommonMember] = field(default_factory=list)


@dataclass
class CppCommonMember:
    """A single variable within a COMMON block."""
    name: str = ""
    type: CppType = field(default_factory=lambda: CppFundamentalType("f2c_integer", 4))
    offset: int = 0
    is_array: bool = False
    array_extents: List[str] = field(default_factory=list)
    offset: int = 0
    is_array: bool = False
    array_extents: List[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# DATA statement initializers
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CppLambda(CppStatement):
    """A C++ lambda declaration: auto name = [&](params) -> ret { body };."""
    name: str = ""
    params: List[CppParam] = field(default_factory=list)
    body: List[CppStatement] = field(default_factory=list)
    return_type: Optional[CppType] = None  # None = void
    comment: str = ""


@dataclass
class CppDataInit(CppStatement):
    """A DATA-statement-like static initializer.

    Emitted as a sequence of static-variable assignments or
    ``memcpy`` for array DATA blocks.
    """
    target: str = ""                     # variable name or address expression
    value: str = ""                      # initializer value expression
    count: int = 1                       # repeat count


# ═══════════════════════════════════════════════════════════════════
# Serialization helpers (architecture audit M-4)
# ═══════════════════════════════════════════════════════════════════

def _dataclass_to_dict(obj) -> dict:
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
    try:
        for f in fields(obj):
            val = getattr(obj, f.name)
            result[f.name] = _dataclass_to_dict(val)
    except TypeError:
        pass
    return result


# Registry of CppStatement subclasses for from_dict dispatch
_STMT_REGISTRY: dict = {}

def _register_stmt_subclasses():
    """Populate _STMT_REGISTRY with all CppStatement subclasses."""
    import sys
    mod = sys.modules[__name__]
    for name in dir(mod):
        cls = getattr(mod, name)
        if isinstance(cls, type) and issubclass(cls, CppStatement) and cls is not CppStatement:
            _STMT_REGISTRY[cls.__name__] = cls


def _dataclass_from_dict(data: dict):
    """Reconstruct a dataclass instance from a dict.

    Uses ``__type__`` for dispatch.  Falls back to plain dict if
    the type is not found in the registry.
    """
    from dataclasses import fields, is_dataclass
    if not isinstance(data, dict) or "__type__" not in data:
        if isinstance(data, list):
            return [_dataclass_from_dict(item) for item in data]
        return data

    type_name = data["__type__"]
    if not _STMT_REGISTRY:
        _register_stmt_subclasses()

    cls = _STMT_REGISTRY.get(type_name)
    if cls is None:
        return {k: _dataclass_from_dict(v) for k, v in data.items()}

    kwargs = {}
    try:
        field_types = {f.name: f.type for f in fields(cls)}
    except TypeError:
        field_types = {}
    for key, val in data.items():
        if key == "__type__":
            continue
        kwargs[key] = _dataclass_from_dict(val)
    try:
        return cls(**kwargs)
    except TypeError:
        return data
