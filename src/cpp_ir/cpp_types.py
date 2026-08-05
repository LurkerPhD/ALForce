"""
C++ type representation (IR layer).

Each ``CppType`` subclass represents a C++ type that can appear
in generated code.  The transformer maps ``FortranType`` → ``CppType``
using compiler flags (``-i8``, ``-r8``) as parameters.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional


# ── Base ────────────────────────────────────────────────────────────

@dataclass
class CppType:
    """Base class for all C++ type IR nodes."""
    pass


def is_void_cpp_type(t) -> bool:
    """Check if a CppType is void/None.

    CppArrayType, CppStringType etc. do NOT have a ``.name`` attribute.
    Only CppFundamentalType has ``.name``.  This helper handles both cases.
    """
    if t is None:
        return True
    if hasattr(t, 'name') and t.name in (None, 'void', ''):
        return True
    return False


# ── Fundamental types ───────────────────────────────────────────────

@dataclass
class CppFundamentalType(CppType):
    """A primitive C++ type (e.g. ``f2c_integer``, ``f2c_real``)."""
    name: str = ""
    size: int = 4  # bytes


_FUNDAMENTAL_TYPE_MAP: Dict[str, CppFundamentalType] = {}
"""Registry of named fundamental types (singletons)."""


def _register_ftype(ft: CppFundamentalType) -> CppFundamentalType:
    _FUNDAMENTAL_TYPE_MAP[ft.name] = ft
    return ft


# Predefined fundamental type singletons
# (size varies by -i8 / -r8 flags; these are defaults)

_F2C_VOID      = _register_ftype(CppFundamentalType("void", 0))
_F2C_INTEGER   = _register_ftype(CppFundamentalType("f2c_integer", 4))
_F2C_REAL      = _register_ftype(CppFundamentalType("f2c_real", 4))
_F2C_R8        = _register_ftype(CppFundamentalType("f2c_r8", 8))
_F2C_DOUBLE    = _register_ftype(CppFundamentalType("f2c_double", 8))
_F2C_COMPLEX   = _register_ftype(CppFundamentalType("f2c_complex", 8))
_F2C_DCMPLX    = _register_ftype(CppFundamentalType("f2c_dcomplex", 16))
_F2C_LOGICAL   = _register_ftype(CppFundamentalType("f2c_logical", 4))
_F2C_I1        = _register_ftype(CppFundamentalType("f2c_i1", 1))
_F2C_I2        = _register_ftype(CppFundamentalType("f2c_i2", 2))
_F2C_I4        = _register_ftype(CppFundamentalType("f2c_i4", 4))
_F2C_I8        = _register_ftype(CppFundamentalType("f2c_i8", 8))
_F2C_R4        = _register_ftype(CppFundamentalType("f2c_r4", 4))
_F2C_R16       = _register_ftype(CppFundamentalType("f2c_r16", 16))
_F2C_L1        = _register_ftype(CppFundamentalType("f2c_l1", 1))
_F2C_L2        = _register_ftype(CppFundamentalType("f2c_l2", 2))
_F2C_CHAR      = _register_ftype(CppFundamentalType("char", 1))
_F2C_C32       = _register_ftype(CppFundamentalType("f2c_c32", 32))
# Platform-specific
_F2C_SIZE_T    = _register_ftype(CppFundamentalType("std::size_t", 8))
_F2C_BOOL      = _register_ftype(CppFundamentalType("bool", 1))


# ── Array types ─────────────────────────────────────────────────────

@dataclass
class CppArrayType(CppType):
    """Column-major array type (``f2c::arr<T, N>`` or ``f2c::arr_view<T, N>``).

    ``extents`` holds the dimension-size expressions as strings
    (e.g. ``["10", "n", "*"]``).  Empty extents means assumed-size.

    ``lower_bounds`` holds per-dimension lower-bound expressions
    (e.g. ``["0", "1"]`` for Fortran ``dimension a(0:*, :)``).
    Default 1-based: all entries are ``"1"``.
    """
    element_type: CppType = field(default_factory=CppFundamentalType)
    extents: List[str] = field(default_factory=list)
    lower_bounds: List[str] = field(default_factory=list)
    is_view: bool = False  # True → arr_view (non-owning), False → arr (owning)
    is_assumed_size: bool = False
    is_assumed_shape: bool = False  # True → Fortran assumed-shape (:), extent unknown


# ── String types ────────────────────────────────────────────────────

@dataclass
class CppStringType(CppType):
    """Fixed-length C++ string type (``f2c::string<N>``)."""
    length: int = 1  # CHARACTER length (1 by default)


# ── Pointer types ───────────────────────────────────────────────────

@dataclass
class CppPointerType(CppType):
    """Pointer type (raw ``T*`` or function pointer).

    For function pointers (``is_function=True``), ``pointee_type``
    is unused and ``signature`` carries the full ``void (*)(void*)`` text.
    """
    pointee_type: CppType = field(default_factory=CppFundamentalType)
    is_function: bool = False
    signature: str = ""  # full text for function pointers


# ── Reference types ─────────────────────────────────────────────────

@dataclass
class CppReferenceType(CppType):
    """Reference type (``T&``).

    Sibling of ``CppPointerType``: EQUIVALENCE aliases and similar
    Fortran storage-sharing constructs lower to a C++ reference.  The
    ``&`` spelling is produced by the emitter — never embedded in a
    type name (architecture: C++ syntax decisions live in the emitter).
    """
    pointee_type: CppType = field(default_factory=CppFundamentalType)


# ── Runtime template types ──────────────────────────────────────────

# Semantic kind identifiers for C++ runtime template instantiations
# (f2c::common_ref<T>, f2c::ptr_array<T>, f2c::scalar_ptr<T>).  Code
# must branch on ``kind``, never on the rendered ``name`` text.
KIND_COMMON_REF = "common_ref"
KIND_PTR_ARRAY = "ptr_array"
KIND_SCALAR_PTR = "scalar_ptr"


@dataclass
class CppTemplateType(CppType):
    """A C++ runtime template instantiation (e.g. ``f2c::common_ref<T>``).

    ``kind`` is the semantic identity (one of the KIND_* constants);
    ``name`` carries the full rendered template text for emission.
    The two never mix: semantic decisions read ``kind``, emission
    reads ``name``.
    """
    kind: str = ""
    name: str = ""

    def __post_init__(self):
        # A semantic kind without rendered text would silently emit an
        # empty type; a rendered name without a kind would silently evade
        # every KIND_* branch.  Keep the two halves consistent.
        if self.kind and not self.name:
            raise ValueError(
                f"CppTemplateType kind={self.kind!r} requires a rendered name")
        if self.name and not self.kind:
            raise ValueError(
                f"CppTemplateType name={self.name!r} requires a semantic kind")


# ── Named / struct types ────────────────────────────────────────────

@dataclass
class CppNamedType(CppType):
    """User-defined or library type referenced by name.

    Used for COMMON block structs, derived-type wrappers, etc.
    """
    name: str = ""
    size: int = 0  # bytes (0 = unknown / incomplete)


# ── Serialization ───────────────────────────────────────────────────

_TYPE_KIND_MAP: Dict[str, type] = {
    "CppFundamentalType": CppFundamentalType,
    "CppArrayType": CppArrayType,
    "CppStringType": CppStringType,
    "CppPointerType": CppPointerType,
    "CppReferenceType": CppReferenceType,
    "CppTemplateType": CppTemplateType,
    "CppNamedType": CppNamedType,
}


def cpp_type_to_dict(t: CppType) -> dict:
    """Serialize a ``CppType`` to a JSON-compatible dict."""
    if not isinstance(t, CppType):
        return t  # pass-through for strings
    kind = type(t).__name__
    d = {"__type__": kind}
    for f in t.__dataclass_fields__:
        v = getattr(t, f)
        if isinstance(v, CppType):
            d[f] = cpp_type_to_dict(v)
        elif isinstance(v, list):
            d[f] = [cpp_type_to_dict(x) if isinstance(x, CppType) else x for x in v]
        else:
            d[f] = v
    return d


def cpp_type_from_dict(d: dict) -> CppType:
    """Deserialize a ``CppType`` from a dict."""
    if not isinstance(d, dict) or "__type__" not in d:
        return d  # pass-through
    cls = _TYPE_KIND_MAP.get(d["__type__"])
    if cls is None:
        return d
    kwargs = {}
    for f in cls.__dataclass_fields__:
        if f in d:
            v = d[f]
            if isinstance(v, dict) and "__type__" in v:
                kwargs[f] = cpp_type_from_dict(v)
            elif isinstance(v, list):
                kwargs[f] = [
                    cpp_type_from_dict(x) if isinstance(x, dict) and "__type__" in x else x
                    for x in v
                ]
            else:
                kwargs[f] = v
    return cls(**kwargs)
