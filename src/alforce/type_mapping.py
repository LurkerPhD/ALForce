"""
Unified Fortran → C++ type mapping.

The single source of truth for converting ``FortranType`` into ``CppType``,
respecting compiler flags (``-i8``, ``-r8``) and ABI conventions.

Usage::

    from alforce.type_mapping import fortran_to_cpp_type
    cpp_type = fortran_to_cpp_type(fortran_type, int_width=4, real_width=4)
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import ast
import re

from alforce.ast_nodes import (FortranType, ArrayType, CharacterType,
                          split_literal_kind_suffix)
from alforce.cpp_ir.nodes import CppStructMember
from alforce.pipeline_utils import PipelineError
from alforce.cpp_ir.cpp_types import (
    CppType,
    CppFundamentalType,
    CppArrayType,
    CppStringType,
    CppNamedType,
    CppPointerType,
    char_kind_of,
)


@dataclass
class TypeMappingFlags:
    """Compiler flags that affect type mapping."""
    int_width: int = 4      # 4 or 8 (-i4 / -i8)
    real_width: int = 4     # 4 or 8 (-r8)
    name_suffix: str = "_"  # trailing underscore for COMMON block names
    compiler: str = "gfortran"  # Fortran compiler (affects f2c_r8 width)
    # Whether this conversion session shares memory with native Fortran
    # (no converted PROGRAM unit → the executable still contains Fortran).
    # Derived-type layout is then the Fortran compiler's ABI, so ALLOCATABLE
    # components must mirror the compiler descriptor instead of f2c::arr.
    mixed_build: bool = False


# ═══════════════════════════════════════════════════════════════════
# Internal lookup tables
# ═══════════════════════════════════════════════════════════════════

# ⚠ Drift note (audit 3.9): the parser's compile-time KIND() /
# SELECTED_INT_KIND / SELECTED_REAL_KIND folding constants
# (``src/parser/parser.py`` ``_KIND_*`` / ``_INT_KIND_*_MAX_RANGE`` /
# ``_REAL_KIND_*_MAX_PREC``) encode the Fortran-standard DEFAULT kind
# values (KIND(0)==4 etc.) and are intentionally flag-independent — the
# parser is a leaf and cannot see ``-i8``/``-r8``.  This table maps the
# flag-dependent C++ widths.  The two must stay consistent when a new
# default-kind width is introduced (e.g. ``-i2``/``-r16``).

# Fortran type string → C++ fundamental name (with width template marker)
# {w} is replaced by the effective width (4 or 8).
_BASE_MAP: Dict[str, str] = {
    "INTEGER":          "f2c_i{w}",  # {w} = effective width (4 or 8)
    "INTEGER*1":        "f2c_i1",
    "INTEGER*2":        "f2c_i2",
    "INTEGER*4":        "f2c_i4",
    "INTEGER*8":        "f2c_i8",
    "INTEGER*16":       "f2c_i16",
    "BYTE":             "f2c_i1",
    "REAL":             "f2c_r{w}",  # {w} = effective width (4 or 8)
    "REAL*4":           "f2c_r4",
    "REAL*8":           "f2c_r8",
    # gfortran x86_64 extended precision (80-bit x87, 16-byte storage).
    # Maps to f2c_r16 (long double in runtime/common.h).
    "REAL*10":          "f2c_r16",
    "REAL*16":          "f2c_r16",
    "DOUBLE PRECISION": "f2c_r8",
    "DOUBLEPRECISION":  "f2c_r8",
    "DOUBLE":           "f2c_r8",
    # COMPLEX's {w} is its COMPONENT width, resolved by _fundamental_name
    # into the total-size spelling (c8 at component 4, c16 at component 8) —
    # a plain substitution would wrongly yield c4.  It is written this way
    # only so the reverse-map totality check can enumerate the emitted names.
    "COMPLEX":          "f2c_c{w}",
    "COMPLEX*8":        "f2c_c8",
    "COMPLEX*16":       "f2c_c16",
    # Two 80-bit x87 extended-precision components (32-byte storage on x86_64).
    # Maps to f2c_c32 (pair of f2c_r16 / long double in runtime/common.h).
    "COMPLEX*20":       "f2c_c32",
    "COMPLEX*32":       "f2c_c32",
    "DOUBLE COMPLEX":   "f2c_c16",
    "LOGICAL":          "f2c_l{w}",  # {w} = effective width (4 or 8)
    "LOGICAL*1":        "f2c_l1",
    "LOGICAL*2":        "f2c_l2",
    "LOGICAL*4":        "f2c_l4",
    "LOGICAL*8":        "f2c_l8",
    "LOGICAL*16":       "f2c_l16",
    "CHARACTER":        "char",
}

# Fortran type string → byte size (independent of -i4/-i8 for fixed-kinded types)
_SIZE_MAP: Dict[str, int] = {
    "INTEGER":          4,       # 4 or 8 depending on -i8
    "INTEGER*1":        1,
    "INTEGER*2":        2,
    "INTEGER*4":        4,
    "INTEGER*8":        8,
    "INTEGER*16":       16,
    "BYTE":             1,
    "REAL":             4,       # 4 or 8 depending on -r8
    "REAL*4":           4,
    "REAL*8":           8,
    "REAL*10":          16,
    "REAL*16":          16,
    "DOUBLE PRECISION": 8,
    "DOUBLEPRECISION":  8,
    "DOUBLE":           8,
    "DOUBLE COMPLEX":   16,
    "COMPLEX":          8,       # 8 or 16 depending on -r8
    "COMPLEX*8":        8,
    "COMPLEX*16":       16,
    "COMPLEX*20":       32,
    "COMPLEX*32":       32,
    "LOGICAL":          4,
    "LOGICAL*1":        1,
    "LOGICAL*2":        2,
    "LOGICAL*4":        4,
    "LOGICAL*8":        8,
    "LOGICAL*16":       16,
    "CHARACTER":        1,
}


def _resolve_width(base: str, flags: TypeMappingFlags) -> int:
    """Return the effective width for a bare (un-kinded) Fortran type.

    ``LOGICAL`` follows ``INTEGER``: gfortran/ifort promote LOGICAL with
    ``-fdefault-integer-8`` (``common.h`` builds ``f2c_logical``'s storage on
    ``f2c_logical_t``, which is int64_t under ``-i8``).  Returning the fixed
    4 for it silently gave ``-i8`` builds a 4-byte logical.
    """
    if base in ("INTEGER", "LOGICAL"):
        return flags.int_width
    if base in ("REAL", "DOUBLE PRECISION", "COMPLEX"):
        return flags.real_width
    return 4


def _fundamental_name(base: str, effective_width: int) -> str:
    """Return the C++ type name for a given Fortran base type + width."""
    name = _BASE_MAP.get(base, "")
    if not name:
        raise PipelineError(
            f"type_mapping: no C++ type for Fortran base '{base}' — "
            "refusing to silently fall back to f2c_integer")
    # For bare types (no explicit kind), width-dependent:
    if base == "INTEGER":
        return f"f2c_i{effective_width}"
    if base == "REAL":
        return f"f2c_r{effective_width}"
    if base == "COMPLEX":
        # With -r8 a bare COMPLEX is promoted to COMPLEX*16; effective_width
        # is the COMPONENT width (real_width, 4 or 8).
        if effective_width >= 8:
            return "f2c_c16"
        return "f2c_c8"
    if base == "DOUBLE PRECISION":
        return "f2c_r8"
    if base == "LOGICAL":
        return f"f2c_l{effective_width}"
    if base == "CHARACTER":
        return "char"
    # A table entry carrying a ``{w}`` placeholder (_BASE_MAP's bare
    # INTEGER/REAL/COMPLEX/LOGICAL) is resolved with this width; every
    # other entry is already explicit.
    return name.replace("{w}", str(effective_width))


def _fundamental_size(base: str, effective_width: int,
                      flags: Optional[TypeMappingFlags] = None) -> int:
    """Return the byte size for a given Fortran base type + width."""
    if base in ("INTEGER",):
        return effective_width
    if base == "REAL":
        return effective_width
    if base == "DOUBLE PRECISION":
        return double_precision_size(flags)
    if base == "COMPLEX":
        return effective_width * 2
    if base == "LOGICAL":
        return effective_width
    size = _SIZE_MAP.get(base)
    if size is None:
        raise PipelineError(
            f"type_mapping: no byte size for Fortran base '{base}' — "
            "refusing to silently fall back to 4 bytes")
    return size


def double_precision_size(flags: Optional[TypeMappingFlags] = None) -> int:
    """Byte size of DOUBLE PRECISION / ``f2c_r8`` under the given flags.

    Mirrors ``src/runtime/common.h``: DOUBLE PRECISION is 8 bytes in every
    configuration.  ifort -r8 promotes only REAL (not DOUBLE PRECISION), and
    gfortran -r8 builds pair -fdefault-real-8 with -fdefault-double-8
    (GFORTRAN_DP8) so DOUBLE PRECISION stays 8 bytes too.  The historical
    gfortran -r8 16-byte (binary128) model was removed with the common.h
    f2c_r8 = long double branch — 16-byte storage never matched the
    Fortran side of a mixed build.
    """
    return 8


def fortran_scalar_size(ftype: str,
                        flags: Optional[TypeMappingFlags] = None) -> int:
    """Byte size of a scalar Fortran type string — single authority.

    The one place a consumer resolves a Fortran type string (``"DOUBLE
    COMPLEX"``, ``"INTEGER*8"``, ``"CHARACTER*10"``) to a byte count.
    Promoted from ``CommonLayoutPass._fort_type_size``, which was a
    hand-maintained DUPLICATE of ``_SIZE_MAP`` + ``_fundamental_size`` and
    drifted (audit round 12 F7: it missed DOUBLE COMPLEX, sizing a
    two-member block 8 bytes where the runtime binder strides 16).

    Semantics (identical to the original COMMON-layout fallback):
      - bare ``INTEGER``/``LOGICAL`` → ``flags.int_width`` (flag-aware;
        ``_SIZE_MAP``'s bare 4 is *not* consulted for these)
      - bare ``REAL`` → ``flags.real_width``
      - bare ``COMPLEX`` → ``flags.real_width * 2``
      - ``DOUBLE PRECISION`` / ``DOUBLE`` → ``double_precision_size`` (8)
      - ``DOUBLE COMPLEX`` → 16
      - ``CHARACTER`` → 1; ``CHARACTER*N`` → N
      - ``INTEGER*N`` / ``REAL*N`` / ``COMPLEX*N`` / ``LOGICAL*N`` → N —
        the TOTAL byte size (``COMPLEX*16`` → 16), the ``_SIZE_MAP`` key
        convention, never a component width

    An unrecognized type string raises ``PipelineError`` rather than
    silently sizing as the default integer (the old table's last-resort
    fallback).  ``flags=None`` → i4/r4 defaults.
    """
    if flags is None:
        flags = TypeMappingFlags()
    base = str(ftype).strip().upper()

    if base == "CHARACTER":
        return 1
    if base.startswith("CHARACTER*"):
        m = re.match(r"CHARACTER\*(\d+)$", base)
        if m:
            return int(m.group(1))
        raise PipelineError(
            f"type_mapping: cannot parse CHARACTER length in '{ftype}' — "
            "refusing to guess a byte size")

    # Kinded non-character types: ``*N`` IS the total byte size
    # (COMPLEX*16 → 16, INTEGER*8 → 8), matching the _SIZE_MAP keys.
    m = re.match(r"(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)$", base)
    if m:
        return int(m.group(2))

    # Bare LOGICAL follows the integer width (-i4/-i8), the historical
    # COMMON-layout rule; _SIZE_MAP's flag-independent 4 would mis-size an
    # -i8 block.
    if base == "LOGICAL":
        return flags.int_width

    # Remaining bare/named types (INTEGER, REAL, COMPLEX, DOUBLE PRECISION,
    # DOUBLE, DOUBLE COMPLEX, BYTE, ...): flag-aware through
    # _fundamental_size (bare REAL/COMPLEX use the effective width, DOUBLE
    # PRECISION goes through double_precision_size, everything else reads
    # _SIZE_MAP).
    return _fundamental_size(base, _resolve_width(base, flags), flags)


def is_intrinsic_type_name(name: str) -> bool:
    """Whether *name* is a Fortran intrinsic TYPE spelling this table maps.

    F2018 R1512 writes a procedure interface as EITHER an
    ``interface-name`` OR a ``declaration-type-spec`` — ``procedure(integer),
    pointer :: p`` declares a function returning INTEGER, with no interface
    name anywhere.  The two share one slot in the source, so a consumer that
    needs to tell them apart asks whether the slot is a type; ``_BASE_MAP``
    (this module's statement of every Fortran type spelling it maps) is that
    answer, never a second keyword list.
    """
    base = str(name or "").strip().upper()
    if base in _BASE_MAP:
        return True
    m = re.match(r"CHARACTER\*(\d+)$", base)
    return bool(m)


def fortran_scalar_cpp_name(ftype: str,
                            flags: Optional[TypeMappingFlags] = None) -> str:
    """C++ scalar type name for a Fortran type string — single authority.

    The C++-name counterpart of ``fortran_scalar_size``: the one place a
    consumer resolves a Fortran type string (``"DOUBLE COMPLEX"``,
    ``"INTEGER*8"``, ``"CHARACTER*10"``) to the C++ type name it stores
    through.  Promoted from ``src/cpp_ir/blockdata.cpp_type``, which was a
    hand-maintained DUPLICATE of ``_BASE_MAP``/``_fundamental_name`` and
    drifted (audit round 13 F2: it missed DOUBLE COMPLEX, naming a 16-byte
    member ``f2c_integer``).

    Semantics follow the type_mapping tables for every legal type string —
    the old blockdata table returned the same names for everything the
    corpus exercised; the drift cases (DOUBLE COMPLEX, kinded ``*N`` widths
    outside the old inline maps, bare CHARACTER) now follow the authority:
      - bare ``INTEGER``/``REAL``/``DOUBLE PRECISION``/``LOGICAL`` →
        f2c_integer / f2c_real / f2c_r8 / f2c_logical
      - bare ``COMPLEX`` → f2c_c8 (f2c_c16 under -r8)
      - ``DOUBLE COMPLEX`` → f2c_c16
      - ``CHARACTER`` → char; ``CHARACTER*N`` → ``f2c::fstring<N>``
      - ``INTEGER*N``/``REAL*N``/``COMPLEX*N``/``LOGICAL*N``/``BYTE`` →
        the ``_BASE_MAP`` entry (``INTEGER*8``→f2c_i8, ``REAL*8``→f2c_r8,
        ``COMPLEX*8``→f2c_c8, ``COMPLEX*16``→f2c_c16,
        ``LOGICAL*1``→f2c_l1, ...)

    An unrecognized type string raises ``PipelineError`` rather than
    silently naming it ``f2c_integer`` (the old table's last-resort
    fallback).  ``flags=None`` → i4/r4 defaults.
    """
    if flags is None:
        flags = TypeMappingFlags()
    base = str(ftype).strip().upper()

    # CHARACTER*N → the fixed-length runtime string type (bare CHARACTER is
    # the raw ``char`` fundamental from _BASE_MAP).
    if base == "CHARACTER":
        return _BASE_MAP["CHARACTER"]  # "char"
    if base.startswith("CHARACTER*"):
        m = re.match(r"CHARACTER\*(\d+)$", base)
        if m:
            return fstring_type_name(int(m.group(1)))
        raise PipelineError(
            f"type_mapping: cannot parse CHARACTER length in '{ftype}' — "
            "refusing to guess a C++ type name")

    # Kinded non-character types: the *_N key is in _BASE_MAP verbatim
    # (INTEGER*8 → f2c_i8, COMPLEX*16 → f2c_c16, LOGICAL*1 → f2c_l1).
    m = re.match(r"(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)$", base)
    if m:
        name = _BASE_MAP.get(base)
        if name:
            return name
        raise PipelineError(
            f"type_mapping: no C++ type name for '{ftype}' — refusing to "
            "silently fall back to f2c_integer")

    # Remaining bare/named types (INTEGER, REAL, COMPLEX, LOGICAL, DOUBLE
    # PRECISION, DOUBLE, DOUBLE COMPLEX, BYTE, ...): the width is resolved
    # here and substituted into the name's ``{w}`` placeholder, so a bare
    # type yields its EXPLICIT spelling (f2c_i4/f2c_i8, f2c_r4/f2c_r8,
    # f2c_c8/f2c_c16, f2c_l4/f2c_l8) rather than a runtime alias whose width
    # a per-file macro decides.
    return _fundamental_name(base, _resolve_width(base, flags))


def fortran_rule_to_cpp_type(rule: Union[str, Tuple[str, int], List[Any], None], flags: Optional[TypeMappingFlags] = None) -> CppType:
    """C++ type for a Fortran implicit-typing rule value — single authority.

    ``rule`` is an IMPLICIT-statement rule value exactly as the parser stores
    it: the ``(type, kind)`` tuple (kind 0 = the default width), the
    historical bare type string, or the JSON round-trip ``[type, kind]``
    list.  This is the ONE forward ``(type, kind) → CppType`` conversion for
    *rule* values: ``ImplicitResolverPass`` (implicitly-typed variables
    / dummies / FUNCTION return types) and ``ParamCollectPass`` (a PARAMETER
    with no explicit type on its declaration) both call it, so the two can
    never disagree about what ``IMPLICIT REAL*8 (A-H)`` means — the same
    drift class audit round-17 found in the reverse direction.

    The kind is threaded through the type-name/size authorities
    (``fortran_scalar_cpp_name`` / ``fortran_scalar_size``): ``REAL*8``
    → ``f2c_r8``/8, ``INTEGER*2`` → ``f2c_i2``/2, ``LOGICAL*1`` →
    ``f2c_l1``/1 — an explicit kind is never silently demoted to the default
    width (audit round 9 F2, kept).  A kind that the authorities have no
    legal spelling for (``DOUBLE PRECISION``, ``BYTE``, ...: the parser
    cannot attach ``*N`` to them) is dropped rather than invented.

    A kind EQUAL to the flag's default width (``INTEGER*4`` under -i4,
    ``REAL*8`` under -r8) keeps the plain ``f2c_integer`` / ``f2c_real``
    spelling rather than the ``f2c_i4`` / ``f2c_r8`` alias: the two are the
    same underlying type in that configuration and the plain name preserves
    the historical "this is the default kind" identity that consumers of
    implicit types have always seen.  ``LOGICAL`` is the exception — its
    ``*N`` widths are distinct storage types (``f2c_l1`` = int8_t), so a
    kinded LOGICAL always takes the ``*N`` spelling; that is the one place
    the pre-round-18 implicit resolver lost the kind's width.

    ``CHARACTER``'s kind is its LENGTH: ``CHARACTER*10`` → ``f2c::fstring<10>``,
    the same spelling an explicit ``CHARACTER(LEN=10)`` gets.  A BARE
    ``IMPLICIT CHARACTER`` (kind 0) is length 1 and keeps the raw ``char``
    fundamental that both consumers have always emitted.  (An earlier version
    returned ``char`` for EVERY CHARACTER rule before looking at the kind, so
    ``IMPLICIT CHARACTER*10`` silently lost its width and emitted code that
    did not compile — audit R27-3.)

    An unrecognized base raises ``PipelineError`` (via the name authority)
    rather than silently minting ``f2c_integer``.  ``flags=None`` → i4/r4.
    """
    if flags is None:
        flags = TypeMappingFlags()
    if isinstance(rule, (tuple, list)) and len(rule) >= 1:
        base, kind = rule[0], (rule[1] if len(rule) > 1 else 0)
    else:
        base, kind = rule, 0
    base = (base or "").upper()
    if base == "CHARACTER":
        # CHARACTER's rule kind is its LENGTH.  The structural answer is
        # ``CppStringType`` — the same node an explicit ``CHARACTER(LEN=n)``
        # maps to via ``_map_character_type`` — NOT a ``CppFundamentalType``
        # spelled ``f2c::fstring<n>``: the emitter tests ``isinstance(t,
        # CppStringType)`` to decide zero-initialization and other
        # string-only handling, so a name that merely LOOKS right silently
        # loses every structural decision.  A bare rule (kind 0) is length 1.
        #
        # A NEGATIVE kind is the ``LEN=*`` marker of
        # ``IMPLICIT CHARACTER(LEN=*)(Q)`` (F2018 R865), carried as the same
        # ``-1`` a declaration uses.  It must stay ``-1`` — the sanitized
        # length-1 default would type a contained procedure's dummy as a
        # length-1 object where the declaration says assumed length, and the
        # entity's own length (its value's, for a named constant, F2018
        # 7.4.4.2) is resolved per entity by CharLenResolutionPass.
        return CppStringType(length=kind if kind else 1)
    if base in ("INTEGER", "REAL") and (not kind or kind == _resolve_width(
            base, flags)):
        # Default-width rule (bare, or an explicit kind that IS the default):
        # the width is known HERE, so name it explicitly rather than emitting
        # a runtime alias whose width a per-file macro decides.  ``-i8`` →
        # f2c_i8, default → f2c_i4.  Nothing in generated code then depends
        # on which configuration compiled it.
        w = _resolve_width(base, flags)
        return CppFundamentalType(f"f2c_{'i' if base == 'INTEGER' else 'r'}{w}",
                                  w)
    # Kinded rules (and bare LOGICAL/COMPLEX): resolve through the single
    # name/size authorities.  COMPLEX's rule kind is the COMPONENT width
    # (the parser halves ``COMPLEX*N``), while the authorities key on the
    # total byte size (COMPLEX*16 = 2 × 8-byte components).
    if kind and base in ("INTEGER", "REAL", "LOGICAL", "COMPLEX", "CHARACTER"):
        # CHARACTER's rule kind is the LENGTH, and ``CHARACTER*N`` is exactly
        # how the name authority spells it (``f2c::fstring<N>``), so it takes
        # the same path as the numeric kinds rather than a special case.
        spelling = f"COMPLEX*{kind * 2}" if base == "COMPLEX" \
            else f"{base}*{kind}"
    else:
        spelling = base
    return CppFundamentalType(fortran_scalar_cpp_name(spelling, flags),
                              fortran_scalar_size(spelling, flags))


# ═══════════════════════════════════════════════════════════════════
# Public API
# ═══════════════════════════════════════════════════════════════════

# Reverse of _BASE_MAP: C++ fundamental name → the Fortran type string it
# was produced from.  The forward map is not injective (INTEGER and BYTE
# both name f2c_i1-family types; bare INTEGER is flag-dependent), so each
# C++ name maps to the UNAMBIGUOUS Fortran spelling that `_BASE_MAP` /
# `_fundamental_name` turn back into the same C++ name and the same byte
# size under every -i4/-i8/-r8 combination — a kinded spelling wherever
# the bare one would be flag-dependent (COMPLEX*8, not COMPLEX, because
# bare COMPLEX becomes f2c_c16 under -r8).
#
# This is the single authority for "I already hold a lowered CppType, what
# Fortran type is it?" (audit round 17 F-5: symbol_collector,
# common_layout, common_lowering and cray_pointer_resolver each kept their
# own table and drifted).
_CPP_TO_FORTRAN_BASE: Dict[str, str] = {
    # No bare-INTEGER/REAL entry: the generator emits explicit widths, so a
    # default-kind name is never produced and never needs reversing.  The
    # kinded spellings below round-trip through ``_BASE_MAP`` and
    # ``fortran_scalar_size`` unchanged.
    "f2c_i1":         "INTEGER*1",
    "f2c_i2":         "INTEGER*2",
    "f2c_i4":         "INTEGER*4",
    "f2c_i8":         "INTEGER*8",
    "f2c_i16":        "INTEGER*16",
    "f2c_r4":         "REAL*4",
    # One entry, because REAL*8 and DOUBLE PRECISION are ONE type (8 bytes
    # each; the gfortran -r8 model that made DP 16-byte binary128 is gone —
    # see common.h).  REAL*8 is the spelling that agrees with COMPLEX*16's
    # components, so the same component type never has two Fortran names.
    "f2c_r8":         "REAL*8",
    "f2c_r16":        "REAL*16",
    "f2c_c8":         "COMPLEX*8",
    "f2c_c16":        "COMPLEX*16",
    "f2c_c32":        "COMPLEX*32",
    "f2c_l4":         "LOGICAL*4",
    "f2c_l1":         "LOGICAL*1",
    "f2c_l2":         "LOGICAL*2",
    "f2c_l8":         "LOGICAL*8",
    "f2c_l16":        "LOGICAL*16",
    "char":           "CHARACTER",
}


def cpp_name_to_fortran_base(cpp_name: str) -> Optional[str]:
    """Fortran type string for a lowered C++ fundamental name — or ``None``.

    The reverse of ``_BASE_MAP``: every name ``type_mapping`` produces has
    an entry, and each entry round-trips through
    ``fortran_scalar_cpp_name`` / ``fortran_scalar_size``.  ``None`` (not a
    guessed default) for anything else, so a caller keeps its own fallback
    instead of silently force-labelling an unknown type.
    """
    return _CPP_TO_FORTRAN_BASE.get(cpp_name)




# ═══════════════════════════════════════════════════════════════
# Runtime C++ type name helpers — single source of truth
# ═══════════════════════════════════════════════════════════════

# The ONE array name generated code declares: ``f2c::array`` is an alias
# template dispatching to whichever implementation the shape calls for
# (arr / farrs / farrs_view / fortran_array).  See runtime/array_dispatch.h
# for why a declaration should not have to name the storage family.
ARR_TEMPLATE = "f2c::array"



def fortran_literal_text(payload: str) -> str:
    """A FORTRAN character literal spelling the characters *payload*.

    The inverse of ``character_literal_payload``, and a LITERAL in Fortran's
    sense — no escape sequences at all (``\\`` is an ordinary character in a
    Fortran literal), so the spelling is chosen by what the payload contains:
    the quote kind it does not use, with any occurrence of that kind doubled.

    A caller that holds characters (from a value it computed, or decoded from
    a rendered C++ literal) and needs to present them to a Fortran-literal
    reader uses this, rather than re-using the C++ text: the two readers
    unescape different things, and handing one a literal written for the other
    silently doubles every backslash.
    """
    if "'" not in payload:
        return "'" + payload + "'"
    if '"' not in payload:
        return '"' + payload + '"'
    return "'" + payload.replace("'", "''") + "'"


def character_literal_cpp(payload: str) -> str:
    """The C++ literal text for the characters *payload* (with quotes).

    The one escaper for a Fortran CHARACTER constant's bytes, shared by every
    producer of such a literal (``literal_to_cpp``, the HOLLERITH wrapper, the
    constant-expression renderer in ``src/param_expr``) and by the reverse
    reader (``cpp_literal_payload`` below) — a producer and its reader that
    disagreed on the escaping would silently corrupt every string that needs
    one.

    A control byte is written as a three-digit octal escape: C++ guarantees
    that exactly three octal digits are consumed, so the escape can never
    absorb the FOLLOWING character (``"\\10" "1"`` would be one character,
    ``"\\010" "1"`` two), and the text stays printable.  Fortran programs put
    control characters in constants routinely — json-fortran's ``newline =
    achar(10)``, toml-f's ``achar(0)`` — and an embedded NUL is otherwise
    silently read as the end of the literal.
    """
    out = []
    for ch in payload:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif code < 0x20 or code == 0x7F or (0x80 <= code <= 0xFF):
            out.append("\\%03o" % code)
        elif 0xDC80 <= code <= 0xDCFF:
            out.append("\\%03o" % (code & 0xFF))
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def character_literal_cpp_text(text: str) -> str:
    """Re-escape an already-rendered C++ character literal.

    For a consumer that holds the literal TEXT a constant rendered to and is
    about to place it in an object (a ``f2c::fstring<N>`` initializer, a
    module's global definition) rather than inside another constant
    expression.  Both need the same literal — with one qualification: the text
    came from a renderer that only escaped backslashes and quotes, so its
    control characters are RAW bytes, and an embedded one (``achar(10)`` →
    ``newline``) is not a valid C++ literal.  Re-escaping here normalizes it,
    and leaves an already-escaped literal byte-identical.

    The reader/writer pair (``cpp_literal_payload`` / ``character_literal_cpp``)
    keeps this lossless: what is read back and written again is the same text.
    """
    payload = cpp_literal_payload(text)
    return text if payload is None else character_literal_cpp(payload)


def cpp_literal_payload(text: Any) -> Optional[str]:
    """The characters a rendered C++ character literal denotes, or None.

    The structural reader for a literal PRODUCED by ``character_literal_cpp``
    (or by an older renderer that only escaped ``\\`` and ``"`` — both are
    read identically).  ``None`` when *text* is not a quoted literal, so a
    caller can tell "this is text a renderer produced" from "this is
    something else entirely".
    """
    if not isinstance(text, str) or len(text) < 2 \
            or text[0] != '"' or text[-1] != '"':
        return None
    src = text[1:-1]
    out = []
    i = 0
    while i < len(src):
        ch = src[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= len(src):
            out.append("\\")
            break
        nxt = src[i]
        if nxt.isdigit() and nxt < "8":
            digits = ""
            while i < len(src) and len(digits) < 3 \
                    and src[i].isdigit() and src[i] < "8":
                digits += src[i]
                i += 1
            out.append(chr(int(digits, 8)))
            continue
        out.append({"n": "\n", "t": "\t", "r": "\r", "0": "\0",
                    "\\": "\\", '"': '"', "'": "'"}.get(nxt, nxt))
        i += 1
    return "".join(out)


def literal_to_cpp(lit_type: str, value: Any) -> Optional[str]:
    """Render one scalar PARAMETER literal ``(value, lit_type)`` to C++ text.

    Shared core for both initializer representations — the re-parsed AST path
    (ModuleUsePass ``_ast_param_init_to_cpp``) and the typed HIR path
    (``_resolve_literal``) — so the literal rendering can never diverge
    between external and converted modules.  Returns ``None`` for a literal
    kind this core does not render (HOLLERITH / COMPLEX are handled by the
    HIR walker, which needs the full expression node).
    """
    lit_type = (lit_type or "").upper()
    if lit_type == "INTEGER":
        return str(value)
    if lit_type in ("REAL", "DOUBLE"):
        # KIND suffix stripped by the single authority (named AND digit
        # forms — ``2.5_8`` must not reach the C++ literal).
        v = split_literal_kind_suffix(str(value))[0]
        if "." not in v and "e" not in v.lower():
            v += ".0"
        return v
    if lit_type == "LOGICAL":
        sv = str(value).upper()
        return "true" if sv in (".TRUE.", ".T.", "TRUE") else "false"
    if lit_type == "CHARACTER":
        payload = character_literal_payload(value)
        if payload is None:
            # Not a quoted literal — the value is already the TEXT (a
            # caller-rendered payload), the historical behavior: it is
            # escaped and quoted so the result is a C++ literal, and the
            # escaper normalizes any raw control byte it carries.
            return character_literal_cpp(str(value))
        return character_literal_cpp(payload)
    return None


def character_literal_payload(value: Any) -> Optional[str]:
    """The characters a CHARACTER literal denotes, without its delimiters.

    Single authority for reading a Fortran CHARACTER literal's text: strips
    the surrounding quotes (either kind) and collapses a doubled quote to the
    one character it stands for (``'it''s'`` → ``it's``).  A kind prefix
    (``CK_'x'``) never reaches here — the parser stores the literal without
    it.  ``None`` when *value* is not a quoted literal.

    Both consumers need the same answer for "what is this literal's text":
    ``literal_to_cpp`` renders it into a C++ literal, and the length of a
    ``CHARACTER(LEN=*), PARAMETER`` is that text's length (F2018 7.4.4.2).
    """
    if value is None:
        return None
    s = str(value)
    if len(s) < 2 or s[0] != s[-1] or s[0] not in ("'", '"'):
        return None
    q = s[0]
    return s[1:-1].replace(q * 2, q)


def fstring_type_name(length: int) -> str:
    """C++ runtime type name for a fixed-length Fortran string."""
    return f"f2c::fstring<{length}>"


def fstring_dyn_type_name() -> str:
    """C++ runtime type name for a deferred-length (dynamic) Fortran string."""
    return "f2c::fstring_dyn"


def fstring_view_type_name() -> str:
    """C++ runtime type name for an assumed-length string view."""
    return "f2c::fstring_view"


def fstrs_view_type_name() -> str:
    """C++ runtime type name for a CHARACTER array of runtime element length.

    ``CHARACTER(LEN=*) :: JCARD(10)`` and ``CHARACTER(LEN=MWLEN) :: WORDS(N)``
    are a flat char buffer plus a hidden *element* length; this is the view
    that turns that pair back into a 1-based ``jcard(i)``.  Distinct from
    ``fstring_view`` (a single CHARACTER, no element subscript) and from
    ``farrs_view`` (whose element stride is a compile-time constant).
    """
    return "f2c::fstrs_view"


def f2c_len_type_name() -> str:
    """C++ runtime type name for a Fortran CHARACTER length slot."""
    from alforce.abi.names import abi_len_type_name

    return abi_len_type_name()


def int_type_name(width: int) -> str:
    """C++ runtime integer type name for a byte width (``f2c_i8``, ...).

    Delegates to ``_BASE_MAP`` (INTEGER*N → f2c_iN); a width without an
    explicit entry names itself (f2c_i<width>).
    """
    return _BASE_MAP.get(f"INTEGER*{width}", f"f2c_i{width}")


def arr_type_name(elem_name: str, ndim: int,
                  omit_rank: bool = False) -> str:
    """C++ runtime array type name (``f2c::arr``).

    The rank is ALWAYS the Fortran rank.  There is no "unknown extent" form:
    an assumed-size dummy (``REAL A(LDA,*)``) keeps its rank because the
    source says ``A(i,j)`` and ``operator()`` requires ``sizeof...(I) == N``,
    and its last extent is emitted as a bounded placeholder by the ABI
    binder (see ``abi.calling._emit_array_derefs``).  A rank-less
    ``f2c::arr<T, 0>`` would mean "the last extent does not exist", which is
    the one shape a bounded placeholder cannot cover — so no producer may
    name it.

    ``omit_rank`` emits the single-argument form ``f2c::arr<elem>`` (default
    rank template arg) for rank 1.
    """
    prefix = ARR_TEMPLATE
    if omit_rank:
        return f"{prefix}<{elem_name}>"
    return f"{prefix}<{elem_name}, {ndim}>"


def fortran_descriptor_type_name(elem_name: str, rank: int, *, alloc_contiguous: bool = False) -> str:
    """C++ runtime type name for a native-Fortran array descriptor view.

    Used for USE-imported ALLOCATABLE (deferred-shape) module variables whose
    defining module stays native Fortran: the linker symbol is a compiler-
    specific descriptor object, referenced through ``f2c::fortran_array``.

    Spelled as ``f2c::array<T, N, f2c::abi>`` (or ``f2c::array<T, N, f2c::alloc>``
    for genuine contiguous Fortran ALLOCATABLE declarations per F2018 8.5.7) —
    the one declaration name — and NOT by inference from the shape: the marker
    records that the bytes belong to the native ABI.
    """
    marker = "f2c::alloc" if alloc_contiguous else "f2c::abi"
    return f"{ARR_TEMPLATE}<{elem_name}, {rank}, {marker}>"


def is_char_result_descriptor_type(t: Any) -> bool:
    """True when a CHARACTER function's RESULT type is the descriptor object.

    ``CHARACTER(LEN=:), ALLOCATABLE`` — the result's length is set by the
    callee's own assignment, so no compile-time width exists and the result
    cannot be a caller-sized value buffer.  Its native ABI (gfortran
    ``-fdump-tree-original``) is

        void mk (character(kind=1)[1:..__result] * & __result,
                 integer(kind=8) * .__result, ...)

    — the ``CHARACTER*(*)`` hidden-result convention with the result object
    being the caller's ``f2c::fortran_char`` DESCRIPTOR.

    Stated on the TYPE because that is where the question is decidable, so
    both readers of it — the signature builder, which holds the ``HirUnit``,
    and the call site, which holds only the ``return_type``
    CalleeSignaturePass published from that unit — ask one predicate instead
    of each spelling the condition its own way (they had already drifted:
    the call site accepted a deferred POINTER result the signature side does
    not implement).  The ALLOCATABLE attribute is part of the condition, not
    decoration: it is what makes the object this descriptor, and a
    deferred-length POINTER result is a ``f2c::scalar_ptr`` instead.
    """
    from alforce.cpp_ir.cpp_types import CppStringType as _StrT
    return (isinstance(t, _StrT)
            and bool(getattr(t, 'deferred', False))
            and bool(getattr(t, 'allocatable', False)))


def fortran_char_type_name() -> str:
    """C++ runtime type name for a native-Fortran deferred-length ALLOCATABLE
    CHARACTER descriptor view.

    Used for module-scope ``CHARACTER(LEN=:), ALLOCATABLE`` variables (the
    scalar-character analogue of ``fortran_descriptor_type_name``): the
    linker symbol is a compiler-specific descriptor object, referenced
    through ``f2c::fortran_char``.  The descriptor view is the single layout
    for a module ALLOCATABLE character whether the defining module is
    converted or stays native (gap_module_char_mixed_dealloc) — exactly the
    rule ``fortran_descriptor_type_name`` applies to deferred-shape arrays.
    """
    return "f2c::fortran_char"


def char_component_storage_type_name() -> str:
    """C++ runtime type name for a deferred-length ALLOCATABLE CHARACTER
    COMPONENT's RECORD STORAGE.

    A component is not a contiguous ``{data,len}`` descriptor: the reference
    compilers split it between the component's declared position (gfortran:
    the data pointer) and a hidden length word at the END of the record, or
    store one 48-byte rank-0 descriptor inline (ifx).  ``f2c::char_component_
    storage`` is that record storage, and ``f2c::char_component_ref`` is the
    adapter every access uses to bind the split fields back to the ordinary
    ``fortran_char`` surface.  Named here, beside ``fortran_char_type_name``,
    so the declaration (``abi.types.type_to_string``) and the lowering's
    adapter spelling read ONE authority.
    """
    return "f2c::char_component_storage"


def char_component_ref_type_name() -> str:
    """C++ runtime type name of the adapter a deferred-length ALLOCATABLE
    CHARACTER COMPONENT's every access is wrapped in.

    ``f2c::char_component_ref`` derives from ``fortran_char``, so an
    expression of this type behaves exactly like the component's descriptor —
    assignment, comparison, LEN, substring, ALLOCATED, RESIZE, DEALLOCATE —
    while its constructor/destructor-free view semantics publish each
    mutation back to the split record storage.
    """
    return "f2c::char_component_ref"


def char_component_len_member_name(member_cpp_name: str) -> str:
    """Name of the hidden LENGTH word a gfortran record keeps at its end for
    a deferred-length ALLOCATABLE CHARACTER component ``member_cpp_name``.

    gfortran names it ``_<component>_length`` (gcc/fortran/resolve.cc,
    ``resolve_fl_derived0``); the struct emitter places it after every
    declared component and the access adapter reads it there.  ONE spelling,
    so the emitter and every lowering access agree.
    """
    return f"_{member_cpp_name}_length"


def is_char_component_storage_type(t: Any) -> bool:
    """True when *t* is a deferred-length ALLOCATABLE CHARACTER **component**'s
    split record storage (``f2c::char_component_storage``).

    Such a component is never the contiguous ``fortran_char`` descriptor a
    variable/dummy is, so every access must be wrapped by the
    ``f2c::char_component_ref`` adapter (see
    ``char_component_storage_type_name``).  Stated here, on the type, so the
    struct emitter and every lowering access site ask ONE predicate instead
    of each re-deriving the flag.
    """
    from alforce.cpp_ir.cpp_types import CppStringType as _StrT
    return isinstance(t, _StrT) and bool(getattr(t, "component_storage", False))


def array_result_type_name(elem_name: str, rank: int) -> str:
    """C++ runtime type name for an array-valued function's result slot.

    The slot carries the compiler-specific hidden FIRST argument of an
    array-valued function call (gfortran descriptor / ifort data-ptr slot);
    its layout lives in ``f2c::array_result`` (fortran_descriptor.h).
    """
    return f"f2c::array_result<{elem_name}, {rank}>"


def array_result_data_name(elem_name: str, rank: int) -> str:
    """C++ runtime helper recovering the buffer of an array-valued result.

    Callee-side counterpart of ``f2c::array_result``: the hidden FIRST
    argument is a gfortran descriptor / ifort data-ptr slot, and
    ``f2c::result_data`` returns the underlying data pointer.
    """
    return f"f2c::result_data<{elem_name}, {rank}>"


def module_array_is_farrs(cpp_type: Any) -> bool:
    """True when a module explicit-shape array is declared as ``f2c::farrs``.

    THE authority for that declaration decision.  The emitter asks it which
    type to write (``farrs`` vs a raw C array) and the lowering asks it
    whether the name may be subscripted the way Fortran writes it — one
    predicate, so the two sides cannot disagree about a symbol whose type
    they must agree on across translation units.

    The shape qualifies only as a COMPILE-TIME fact: every extent and every
    lower bound a literal.  Then the extents become template arguments and
    the offset folds to a constant.  ``farrs`` is inline storage whose ONLY
    member is ``T _buf[N]``, so the mangled ``F2C_ABI_MODULE`` symbol is
    still the flat column-major data a native Fortran object defines (the
    ABI the raw C array spelling also provides) — the difference is only
    that the body can then write ``stress(i)`` / ``stress({1,9})``.

    Every other shape keeps the raw C array: a non-literal extent has no
    template argument to hold it, and the unknown-bound form (``T x[]``,
    whose extent is a symbol the native module owns) is not a compile-time
    shape at all.
    """
    return _array_shape_is_compile_time(cpp_type)


def local_array_is_farrs(cpp_type: Any) -> bool:
    """True when a BODY-LOCAL array is declared as the inline-storage type.

    The local half of :func:`module_array_is_farrs`, and deliberately a
    separate decision rather than a wider ``module_array_is_farrs``: a
    module array's declaration is shared with every other translation unit
    and so must follow from its SHAPE alone, while a local's may follow
    from its USES — which only the pass that owns both the symbol table and
    the HIR can judge (``src/hir/array_use.py``).  Both read the shape fact
    from one helper, so the two can never disagree about what a
    compile-time shape is.

    The use clearance is required, not optional: the whole-array intrinsics
    and operators are a family of overloads written against ``arr``
    (``abs``, ``any``/``all``/``count``, ``cshift``/``eoshift``, ``pow``,
    the relational operators, ``reshape``, ``vector_subscript`` ...), so a
    ``farrs`` fed to one of them does not compile.  Converting every
    literal-extent local was measured to produce 170 build failures and 6
    DIFFs across the e2e suite.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType
    if not isinstance(cpp_type, CppArrayType):
        return False
    if not getattr(cpp_type, 'local_inline_storage', False):
        return False
    # A descriptor view / raw C buffer / externally-owned member is not this
    # type's job even when its shape is literal: those spellings carry their
    # own storage source (``view_base``) and their own declaration path.
    if getattr(cpp_type, 'view_base', '') or getattr(cpp_type, 'is_c_array', False):
        return False
    return _array_shape_is_compile_time(cpp_type)


def _array_shape_is_compile_time(cpp_type: Any) -> bool:
    """THE shape fact both array-inline-storage decisions read.

    Every extent and every lower bound a literal, and every extent a real
    size.  ``"0"`` is NOT a size: ``CppArrayType`` writes it for an extent
    that is not known at compile time (the assumed-size placeholder, and the
    expression-bound fallback in ``decl_hir``), and it is a digit, so a
    plain ``isdigit`` accepts it — the declaration then becomes a
    zero-length inline buffer (observed as ``farrs<f2c_i8, 0, 1>`` with
    every subscript out of range).

    A lower bound may be NEGATIVE — ``INTEGER :: GRID(0:2, -1:3)`` is a
    compile-time shape like any other, and its ``-1`` becomes a template
    argument.  Requiring a bare ``isdigit`` rejected it, so the array fell
    back to bare C storage while the body subscripted it as a container
    (``grid(1, 1)`` against ``f2c_i4 ...[3 * 5]``): CPP_BUILD_FAIL.  Only
    the EXTENT keeps the strict positive-integer rule — a lower bound of 0
    is ordinary Fortran and of -1 is common, and neither is a size.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType
    if not isinstance(cpp_type, CppArrayType):
        return False
    if not cpp_type.extents or getattr(cpp_type, 'is_assumed_shape', False):
        return False
    # A CRAY POINTEE aliases an address held in a pointer variable; it has no
    # storage of its own, so an inline buffer would be memory nobody reads.
    # Its shape is still a compile-time fact — that is what makes the view's
    # extents fold — but the DECLARATION must stay the non-owning container
    # the ``set_ptr`` fixup assigns into.
    if getattr(cpp_type, 'is_cray_pointee', False):
        return False
    if not all(str(e).strip().isdigit() and int(str(e).strip()) > 0
               for e in cpp_type.extents):
        return False
    lbs = [str(b).strip() for b in (getattr(cpp_type, 'lower_bounds', []) or [])]
    return not lbs or all(
        b.lstrip("-").isdigit() and b.lstrip("-") != "" for b in lbs)


def param_array_is_c_storage(cpp_type: Any) -> bool:
    """Is this PARAMETER ARRAY declared as a raw C array (``T name[N]``)?

    THE authority for that storage decision, read by BOTH the symbol
    (``DeclResolutionPass`` records it on the type every reader sees, so the
    subscript FORM and the declaration cannot disagree) and the two
    emission sites (``param_array_storage_type`` applies it).

    Two conditions, and each excludes a different failure:

    * the shape is not a compile-time fact — ``farrs`` has only an inline
      buffer, so a symbolic extent has nothing to declare;
    * no extent is ZERO.  Fortran allows a zero-sized array, C++ does not:
      ``T name[0]`` is a GNU extension whose object has no ``data()``, so
      passing it to an assumed-shape dummy emitted ``m.data()`` on a raw
      array (measured: gap_dg_zero_sized_14).  A zero-sized constant has no
      elements to spell either, so the empty container is the same value.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType
    if not (isinstance(cpp_type, CppArrayType) and cpp_type.extents):
        return False
    if any(str(e).strip() == "0" for e in cpp_type.extents):
        return False
    # A COMPILE-TIME EXTENT is what a raw C array needs — ``T name[N]`` has no
    # place for a shape the compiler cannot count.  The LOWER BOUND is
    # deliberately not part of this test: ``arr`` carries it as a runtime
    # value (``set_lbound``), so ``z(n(2):*) = x`` can be an ordinary
    # container with its bound applied by a statement, while a raw C array
    # could only drop the bound.  ``_array_shape_is_compile_time`` answers the
    # different question its own name asks (every part a literal, which the
    # inline ``farrs`` template arguments require) and is unchanged.
    return not all(str(e).strip().isdigit() and int(str(e).strip()) > 0
                   for e in cpp_type.extents)


def param_array_storage_type(cpp_type: Any) -> Any:
    """The type a PARAMETER ARRAY is DECLARED with.

    Both PARAMETER emission sites (a module constant at file scope and a
    program-unit constant inside its body) state the same rule, so it lives
    here once.

    The raw C-array spelling (``T name[N]``) is used when the declaration
    needs its initializer to attach as an element list and the shape is not
    a compile-time one.  A ZERO extent is the exception: Fortran allows a
    zero-sized array (``real, parameter :: m(0)``), and C++ has no
    zero-length array — ``T m[0]`` is a GNU extension whose object has no
    ``data()`` (measured: gap_dg_zero_sized_14, where passing it to an
    assumed-shape dummy emitted ``m.data()`` on a raw array).  A zero-sized
    constant has no elements to spell either, so the empty container form
    is both well-formed and the same value.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType
    if not (isinstance(cpp_type, CppArrayType) and cpp_type.extents):
        return cpp_type
    return CppArrayType(
        element_type=cpp_type.element_type,
        extents=list(cpp_type.extents),
        lower_bounds=list(cpp_type.lower_bounds),
        is_c_array=param_array_is_c_storage(cpp_type),
        is_assumed_size=cpp_type.is_assumed_size,
        is_assumed_shape=cpp_type.is_assumed_shape,
        view_base=cpp_type.view_base)


def is_bare_c_array(cpp_type: Any) -> bool:
    """True when a declaration is EMITTED as a bare C array (``T name[N]``).

    ``CppArrayType.is_c_array`` alone is not that answer.  The flag is also
    what an implied-shape PARAMETER array (``integer, parameter :: p(*)``)
    carries before its extent is taken from the initializer (F2018 5.4.7):
    ``DeclResolutionPass`` records it while the shape is still the ``0``
    placeholder, and ``ParamCollectPass`` replaces the whole type with the
    inline container once the extent is known — which is the declaration
    every compile-time-shaped PARAMETER array gets.  A bare C array has no
    such placeholder: its extent IS its array bound, so requiring a
    compile-time shape is what separates "emitted as ``T name[N]``" from
    "this type is not final yet".

    Readers that must tell an ``f2c::arr``/``farrs`` object (which has
    ``flat_elem``/``size``) from a raw array (which has neither) ask this —
    e.g. whether a whole-array part reference can be a view over it.
    """
    return bool(getattr(cpp_type, 'is_c_array', False)) \
        and _array_shape_is_compile_time(cpp_type)


def common_ref_type_name(inner_name: str) -> str:
    """C++ runtime type name for a COMMON block reference member."""
    return f"f2c::common_ref<{inner_name}>"


def ptr_array_type_name(elem_name: str, rank: int = 0) -> str:
    """C++ runtime type name for a Fortran POINTER array."""
    if rank > 0:
        return f"f2c::ptr_array<{elem_name}, {rank}>"
    return f"f2c::ptr_array<{elem_name}>"


def ptr_array_element_char_len_deferred(elem: Any) -> bool:
    """Whether a CHARACTER element of an array POINTER has a DEFERRED LEN.

    ``character(len=:), pointer :: p(:)`` is the one shape whose element
    length is re-taken at every association (F2018 7.4.4.2).  A declared
    length (``len=10`` or ``len=<expr>``) and an assumed one (``len=*``) are
    both fixed at procedure entry, so the prologue records those once.  The
    fact rides on the pointer's type because that is where the declaration
    stated it — the same class of fact as ``rank``.
    """
    if not isinstance(elem, CppStringType):
        return False
    return bool(getattr(elem, 'deferred', False))


def ptr_array_carries_char_len(t: Any) -> bool:
    """Whether an array POINTER's element is the runtime-length CHARACTER.

    True for ``f2c::ptr_array<f2c::fstring<0>>`` — the association whose
    element width the container records itself (see
    ``ptr_array_element_type``), and therefore the only shape with a
    ``set_elem_len`` to call.  Asked from the ELEMENT the pointer states, so
    no consumer re-derives it from the rendered name.
    """
    from alforce.cpp_ir.cpp_types import CppTemplateType, KIND_PTR_ARRAY
    if not isinstance(t, CppTemplateType) or t.kind != KIND_PTR_ARRAY:
        return False
    elem = t.element_type
    return (isinstance(elem, CppStringType)
            and getattr(elem, 'length', None) == 0
            and not getattr(elem, 'deferred', False)
            and not getattr(elem, 'pointer_view', False))


def ptr_array_element_type(elem: Any) -> Any:
    """The element type an array POINTER's association stores.

    A CHARACTER array pointer's LEN is a property of the ASSOCIATION, not of
    a C++ element: ``character(:), pointer :: p(:)`` takes its length from
    the target on each association, while ``character(len=*), pointer`` takes
    it from the caller (F2018 7.4.4.2).  Neither is a compile-time fact, so
    the association's elements are PACKED characters whose width the pointer
    records, not an array of owning string objects.  The runtime's marker for
    "a CHARACTER of runtime length" is ``f2c::fstring<0>`` — the same one
    ``as_char_array`` gives the descriptor form of this array — so the element
    type here is a zero-width, NON-deferred, non-view ``CppStringType``.

    A CHARACTER whose length IS a compile-time constant keeps it: the width is
    then the type's, every element is that many bytes, and the container
    stores them exactly as any other element type.  That is the discriminator
    between the two representations, and it is the type that states it.

    Every other element type is returned unchanged.
    """
    from alforce.cpp_ir.cpp_types import CppStringType, char_kind_of
    if not isinstance(elem, CppStringType):
        return elem
    if getattr(elem, 'pointer_view', False):
        # An ASSUMED-length single CHARACTER pointer shaped like an element:
        # same runtime-width situation, same marker.
        return CppStringType(length=0, char_kind=char_kind_of(elem))
    if getattr(elem, 'deferred', False):
        return CppStringType(length=0, char_kind=char_kind_of(elem))
    length = elem.length
    if not isinstance(length, int) or length <= 0:
        return CppStringType(length=0, char_kind=char_kind_of(elem))
    return elem


def scalar_ptr_type_name(elem_name: str) -> str:
    """C++ runtime type name for a Fortran POINTER scalar."""
    return f"f2c::scalar_ptr<{elem_name}>"


def class_desc_type_name(elem_name: str) -> str:
    """C++ runtime type name for a FINITE POLYMORPHIC (``class(t)``) entity.

    The declared type names the element; the descriptor adds the DYNAMIC type
    a SELECT TYPE guard reads (``runtime/f2c_class_desc.h``).
    """
    return f"f2c::class_desc<{elem_name}>"


def hollerith_type_name(inner_name: str) -> str:
    """C++ runtime type name for a HOLLERITH literal wrapper."""
    return f"f2c::hollerith<{inner_name}>"


def hollerith_chars(text: str) -> Optional[str]:
    """Extract the character payload of a Hollerith constant.

    ``4HEQSS`` → ``EQSS`` (count chars after the ``nH`` marker).
    Returns ``None`` when ``text`` is not a ``nH...`` Hollerith constant.
    """
    m = re.match(r'(\d+)H(.*)', str(text), re.IGNORECASE)
    if not m:
        return None
    count = int(m.group(1))
    return m.group(2)[:count]


# ISO_C_BINDING's two pointer kinds.  They are TYPE(...) in the source but
# NOT derived types: each maps to the opaque C pointer below.  The set is
# named once here so every producer that must recognise them (this mapping,
# the struct-member mapping below, the AST→HIR declaration path) reads one
# answer instead of repeating the spelling.
ISO_C_POINTER_TYPE_NAMES = ("C_PTR", "C_FUNPTR")


def fortran_to_cpp_type(ft: FortranType,
                        flags: Optional[TypeMappingFlags] = None) -> CppType:
    """Convert a ``FortranType`` to the corresponding ``CppType``.

    Args:
        ft: The Fortran type to convert.
        flags: Compiler flags affecting width. ``None`` → defaults (i4, r4).

    Returns:
        The equivalent ``CppType``.
    """
    if flags is None:
        flags = TypeMappingFlags()
    return _map_type(ft, flags)


def bind_c_const_pointee(t: CppType | None, *, scalar: bool, intent_in: bool) -> bool:
    """Qualify direct scalar objects, not descriptors or CHARACTER/array views.

    The C pointer refers to the dummy itself (F2018 18.3.6). A nonpointer
    INTENT(IN) dummy cannot be defined through that association (8.5.10).
    """
    return intent_in and scalar and t is not None and not isinstance(t, CppStringType)


def bind_c_interop_element_type(t: CppType) -> Optional[CppType]:
    """The C type of an interoperable ``BIND(C)`` dummy, or ``None``.

    A ``BIND(C)`` procedure's parameter list IS the C declaration's: the
    standard's interop mapping (F2018 18.3.1) makes an interoperable dummy a
    plain C object passed by address (or by value with VALUE), and maps
    ``character(kind=c_char)`` — a scalar, or the ELEMENT of an array — to C
    ``char``.  The Fortran VIEW type (``f2c::fstring<N>`` / ``f2c::array<T,
    N>``) is a lowering convenience the generated BODY uses; it must never
    appear on the C boundary, and the C boundary has no hidden CHARACTER
    length slot at all.

    ``None`` means the dummy is not the interoperable shape this function
    answers for, so the caller keeps the Fortran-ABI view unchanged:

    * a character whose element length is not 1 (``character(len=8)``) —
      gfortran rejects such a dummy in a ``BIND(C)`` procedure outright
      ("must be of constant length of one or assumed length");
    * an assumed-shape array — its interoperable C form is the
      ``CFI_cdesc_t`` descriptor, not a pointer to the element.

    Callers must additionally exclude assumed-LENGTH characters
    (``character(*)``), whose C form is that same descriptor.
    """
    if isinstance(t, CppArrayType):
        if getattr(t, 'is_assumed_shape', False):
            # An assumed-SHAPE or assumed-RANK array's interoperable C form
            # is the CFI descriptor (``CFI_cdesc_t``), not a pointer to the
            # element — and the view type the caller keeps for an
            # assumed-rank dummy IS that descriptor, byte for byte
            # (``f2c::fortran_array<T, 0>``: the compiler's dope vector with
            # a runtime rank).  So ``None`` here means "keep the descriptor",
            # which is also exactly what a native Fortran caller passes.
            return None
        return bind_c_interop_element_type(t.element_type)
    if isinstance(t, CppStringType):
        if t.length != 1:
            return None
        return CppFundamentalType("char", 1)
    return t


# ═══════════════════════════════════════════════════════════════════
# Internal dispatch
# ═══════════════════════════════════════════════════════════════════

def assumed_type_element_type() -> CppType:
    """The C++ element type of an ASSUMED-TYPE declaration (``TYPE(*)``).

    F2018 R703: the declaration says nothing about the actual's type, so the
    element is a PLACEHOLDER byte.  It is not a guess about the data — every
    address the generated body forms for such a dummy goes through the
    array descriptor's runtime element span (never ``sizeof(T)``) — but it
    keeps the type total, which the typed-HIR gate requires.  Stated once,
    here, because three producers build a ``TYPE(`` declaration's element
    type (the type mapping itself and the two passes that mangle a derived
    type's name).
    """
    return CppFundamentalType("char", 1)


def _map_type(ft: FortranType, flags: TypeMappingFlags) -> CppType:
    """Dispatch to the right handler based on FortranType subclass/content."""
    import re
    base = ft.base.upper()

    # CLASS(*) — the UNLIMITED POLYMORPHIC type-spec (F2018 R703).  It has
    # no declared type: the object's type is whatever it was bound to, and
    # reading a value out of it needs a guard (SELECT TYPE) decided from the
    # DYNAMIC type.  Mapping it to an intrinsic type would be the implicit
    # first-letter rule answering a type question the source never asked
    # (``class(*) :: x`` became ``f2c_r4`` because X starts with X), so it is
    # the opaque address instead — a value no layer can mistake for a real
    # declared type.
    if base == "CLASS(*)":
        return unlimited_polymorphic_cpp_type()

    # TYPE(name) → CppNamedType
    # This is a pure syntactic mapping: the derived-type name is preserved
    # verbatim (case and all).  Case-folding to the lowercase C++ struct name
    # — and escaping one that collides with a C library struct tag — is a
    # name-resolution concern, performed by the declaration/HIR layers
    # (ast_to_hir / symbol_collector / type_decl_pass via
    # ``abi.mangle.derived_type_name``), never here.
    # CLASS(name) → CppNamedType
    # F2018 7.3.2: a ``CLASS(t)`` entity's DECLARED type is ``t`` (the
    # polymorphism is an attribute, not a different type), so the syntactic
    # mapping is the same one ``TYPE(t)`` takes.  CLASS(*) is answered above:
    # it declares no type at all.  Without this the text reached
    # ``_map_scalar_type`` as an unknown base and the whole conversion was
    # refused — the result type of a ``function f(...) result(class(t))``
    # interface, read through a deferred binding, has no other spelling to
    # map from (measured: gap_dg_class_77's ``to_call%get()``).
    if base.startswith("CLASS("):
        m = re.match(r'CLASS\((\w+)\)', ft.base, re.IGNORECASE)
        name = m.group(1) if m else ft.base
        return CppNamedType(name=name)

    if base.startswith("TYPE("):
        m = re.match(r'TYPE\(\s*(\w+|\*)\s*\)', ft.base, re.IGNORECASE)
        name = m.group(1) if m else ft.base
        # ISO_C_BINDING C_PTR is the C pointer type — map to void* (the
        # runtime ABI already passes Fortran dummy args as void*).
        # C_FUNPTR is the C FUNCTION pointer: a different Fortran type
        # (F2018 18.2.3.4 — the two are distinct, so a generic comparing them
        # tells them apart by identity, see ``procedure_designator_cpp_type``)
        # but the same opaque pointer-sized STORAGE, and the ABI models both
        # as ``void*``.  Leaving it a named type declared a function
        # returning a type that exists nowhere (``c_funptr kill_c_funptr();``).
        if name.upper() in ISO_C_POINTER_TYPE_NAMES:
            from alforce.cpp_ir.cpp_types import CppPointerType
            return CppPointerType(
                pointee_type=CppFundamentalType("void", 0))
        if name.strip() == "*":
            # TYPE(*) — the ASSUMED-TYPE spec (F2018 R703).  See
            # ``assumed_type_element_type``.
            return assumed_type_element_type()
        return CppNamedType(name=name)

    # CHARACTER / CHARACTER*N → CppStringType (or CppArrayType if is_array)
    if base == "CHARACTER" or base.startswith("CHARACTER*"):
        if not ft.is_array:
            return _map_character_type(ft)
        # else: defer to array handling below — build element type then wrap.

    # Strip kind suffix like *4, *8 for the lookup (e.g., REAL*4 → REAL)
    clean_base = base
    m = re.match(r'(\w+)\*\d+', base)
    if m:
        clean_base = m.group(1)

    # Array → CppArrayType wrapping the element type
    if isinstance(ft, ArrayType) or ft.is_array:
        return _map_array_type(ft, flags)

    # Scalar → CppFundamentalType
    return _map_scalar_type(clean_base, ft, flags)


def _map_character_type(ft: FortranType) -> CppStringType:
    """Map a CHARACTER type to CppStringType (length-aware).

    ``ft.kind`` is CHARACTER's KIND type parameter — a type parameter of its
    own, independent of the LEN (F2018 7.4.4.2), which is what tells the
    ISO 10646 (UCS-4) kind apart from the default byte kind.  It is recorded
    on the type so a generic interface's specifics can be told apart by it.
    """
    import re
    base = ft.base.upper()
    kind = getattr(ft, 'kind', 0) or 0
    m = re.match(r'CHARACTER\*(\d+)', base)
    if m:
        return CppStringType(length=int(m.group(1)), char_kind=kind)
    # CHARACTER(LEN=:) — deferred length type parameter (allocatable/pointer):
    # the length is set at ALLOCATE time, so no compile-time length exists.
    # Renders f2c::fstring_dyn, whose capacity comes from ALLOCATE.
    if ft.deferred:
        return CppStringType(length=0, deferred=True, char_kind=kind)
    # Bare CHARACTER or CHARACTER*(*) → length from ft or default 1.
    if ft.length < 0:
        # CHARACTER*(*) — assumed-length (dynamic); use length=0 so call_site
        # generates std::string temp + .size() hidden param.
        return CppStringType(length=0, char_kind=kind)
    # An EXPLICIT zero length is a zero-length CHARACTER, not the bare
    # default: ``CHARACTER(LEN=0)`` declares an object that stores nothing
    # and repeats to nothing, while a bare ``CHARACTER`` is LEN=1 (F2018
    # 7.4.4.2).  Both arrive here with ``length == 0``; only the declaration
    # records which one the source wrote (``length_specified``), so the
    # distinction is read from that rather than guessed from the number.
    # Collapsing them compiled ``character(len=0) :: t0`` as one blank, so
    # ``REPEAT(t0,1)`` answered ' ' (measured:
    # gfortran.dg/repeat_2.f90, STOP 6).
    if ft.length == 0 and getattr(ft, 'length_specified', False):
        return CppStringType(length=0, char_kind=kind)
    return CppStringType(length=ft.length if ft.length > 0 else 1,
                         char_kind=kind)


def _map_scalar_type(clean_base: str, ft: FortranType, flags: TypeMappingFlags) -> CppFundamentalType:
    """Map a scalar Fortran type to CppFundamentalType (kind-aware)."""
    if ft.kind:
        # COMPLEX kind stores the component kind (e.g. kind=8 for COMPLEX*16),
        # but _BASE_MAP/_SIZE_MAP keys use total byte size ("COMPLEX*16").
        if clean_base == "COMPLEX":
            kind_key = f"COMPLEX*{ft.kind * 2}"
        else:
            kind_key = f"{clean_base}*{ft.kind}"
        cpp_name = _BASE_MAP.get(kind_key)
        cpp_size = _SIZE_MAP.get(kind_key)
        if cpp_name and cpp_size:
            return CppFundamentalType(name=cpp_name, size=cpp_size)
        raise PipelineError(
            f"type_mapping: no C++ type for '{kind_key}' (base={clean_base}, "
            f"kind={ft.kind}) — refusing to silently drop the kind")
    eff_w = _resolve_width(clean_base, flags)
    return CppFundamentalType(
        name=_fundamental_name(clean_base, eff_w),
        size=_fundamental_size(clean_base, eff_w, flags))


def _map_array_type(ft: FortranType, flags: TypeMappingFlags) -> CppArrayType:
    """Map a Fortran array type to CppArrayType (extents from dimensions)."""
    import re
    elem_ft = getattr(ft, 'element_type', None)
    elem_base = getattr(elem_ft, 'base', '') if elem_ft is not None else ''
    if elem_ft is None or not elem_base.strip():
        # No explicit element type (or an empty default): derive a scalar
        # FortranType from the array's own base, preserving any ``*N`` kind
        # suffix (e.g. ``INTEGER*8`` → f2c_i8), since the kind-stripped base
        # alone would drop it.
        base = ft.base.upper()
        clean_base = base
        m = re.match(r'(\w+)\*\d+', base)
        if m:
            clean_base = m.group(1)
        elem_kind = ft.kind
        if not elem_kind:
            m_kind = re.match(r'(\w+)\*(\d+)', base)
            if m_kind:
                elem_kind = int(m_kind.group(2))
        elem_ft = CharacterType(base=clean_base, kind=elem_kind,
                                length=ft.length,
                                length_specified=getattr(
                                    ft, 'length_specified', False),
                                deferred=ft.deferred)
    elem_cpp = _map_type(elem_ft, flags)
    # Convert dimensions to string extents (+ per-dimension lower bounds).
    # ``lower_bounds`` is part of the Fortran array type (F2018 8.5.8.3:
    # explicit-shape bounds are [lo:hi], lower defaults to 1); CppArrayType
    # documents it as "default 1-based".  Every consumer that re-bases an
    # index with ``idx - lb`` reads this field (or falls back to 1), so a
    # non-1 lower bound (``IBIT(0:15)``, ``A(-1:2)``) must be recorded here —
    # otherwise the flat C-storage offset is computed against the wrong
    # origin (gap_zero_based_module_array_index).  decl_resolution /
    # type_decl_pass re-derive the same lb from HirDim bounds; this is the
    # same rule at the type-mapping layer.
    extents = []
    lower_bounds = []
    for d in ft.dimensions:
        if isinstance(d, list):
            # Range dimension: [lo, hi] or [size] or [":"] (assumed-shape).
            last = d[-1]
            if isinstance(last, dict):
                last = last.get("value", last)
            last_str = str(last).strip()
            if last_str in (":", "*"):
                extents.append("0")  # unknown extent: allocatable needs resize
                lower_bounds.append("1")
            elif len(d) == 2:
                # Explicit [lo, hi] range: extent = (hi) - (lo) + 1 — the
                # array shape is the bound *difference plus one*, not the
                # upper bound itself (F2018 8.5.8.3).  Bounds may be
                # expression strings (e.g. "meldts-1"), so build the
                # arithmetic expression textually; a default lower bound
                # of 1 keeps the plain upper expression (hi - 1 + 1 = hi).
                lo = d[0]
                if isinstance(lo, dict):
                    lo = lo.get("value", lo)
                lo_str = str(lo).strip()
                lower_bounds.append(lo_str.lower())
                if lo_str == "1":
                    extents.append(last_str.lower())
                else:
                    # The bound difference is a CONSTANT whenever both bounds
                    # are literals, and the shape's compile-time-ness decides
                    # how the array is DECLARED (inline container vs bare C
                    # storage) and whether a scalar initializer may be
                    # expanded over its elements.  Left as text, ``map(0:50)
                    # = 3`` was a non-compile-time shape whose initializer
                    # could not be expanded (measured: gap_dg_pr19926).  The
                    # fold is the same authority ``src/hir/dim_expr`` uses for
                    # its own extents, not a second rule.
                    extents.append(nonneg_extent(
                        f"({last_str.lower()})-({lo_str.lower()})+1"))
            else:
                # Lowercase so Fortran identifiers like N become n.  A
                # single explicit-shape-spec ``a(N)`` omits the lower bound
                # (1, F2018 8.5.8.2), so the extent is N — and a NEGATIVE N
                # (``INTEGER, PARAMETER :: a(-1)``) leaves an empty range,
                # whose extent is 0 (5.3.8.3), never a negative count.
                extents.append(nonneg_extent(last_str.lower() if len(d) <= 2
                                             else str(d).lower()))
                lower_bounds.append("1")
        else:
            d_str = str(d).strip()
            if d_str in (":", "*"):
                extents.append("0")
            else:
                extents.append(nonneg_extent(d_str.lower()))
            lower_bounds.append("1")
    return CppArrayType(element_type=elem_cpp, extents=extents,
                        lower_bounds=lower_bounds)


def fold_const_extent(s: str) -> str:
    """Fold a constant integer extent expression to its value."""
    if not isinstance(s, str):
        return s
    t = s.strip()
    if not t or '**' in t or not re.fullmatch(r'[0-9+\-*() ]+', t):
        return s
    v = _eval_int_const(t)
    return str(v) if v is not None else s


def nonneg_extent(s: str) -> str:
    """Fold *s*, then apply the dimension-extent floor of zero (Fortran 5.3.8.3)."""
    folded = fold_const_extent(s)
    try:
        return "0" if int(folded) < 0 else folded
    except ValueError:
        return folded


def _eval_int_const(t: str) -> Optional[int]:
    """Evaluate ``+ - *`` over integer literals, or None."""
    try:
        node = ast.parse(t, mode='eval').body
    except SyntaxError:
        return None

    def ev(n: Any) -> Optional[int]:
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, int) and not isinstance(n.value, bool) else None
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            return None
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            if v is None:
                return None
            return v if isinstance(n.op, ast.UAdd) else -v
        return None

    return ev(node)


def _fold_bound(bound: Any, resolve_bound: Optional[Callable[[str], Optional[int]]]) -> Any:
    """Fold one dimension bound through *resolve_bound* when it is a symbol.

    A numeric bound passes through untouched; a symbolic one (``"n"``) is
    offered to the caller's resolver, which returns an int when the symbol is
    a PARAMETER with a known value.  Unresolvable symbols are returned as-is
    so the caller keeps its previous (symbolic) behaviour.
    """
    if isinstance(bound, dict):
        if bound.get('__type__') == 'FunctionCall':
            # ``tgc(1)`` — an ELEMENT of a named-constant array is itself a
            # constant expression (F2018 19.3: the value of a named constant
            # that is an array is its array value).  The bound arrives as the
            # HIR call shape, so it is handed to the resolver as the
            # designator text that shape spells.
            def _arg_text(a: Any) -> str:
                if isinstance(a, dict):
                    if a.get('__type__') == 'Literal':
                        return str(a.get('value'))
                    return str(a.get('name', ''))
                return str(a)
            text = (f"{bound.get('name', '')}"
                    f"({','.join(_arg_text(a) for a in (bound.get('args') or []))})")
            value = resolve_bound(text) if resolve_bound is not None else None
            return value if value is not None else bound
        bound = bound.get('value', bound)
    if isinstance(bound, (int, float)):
        return int(bound)
    if resolve_bound is None:
        return bound
    name = str(bound).strip()
    value = resolve_bound(name)
    return value if value is not None else bound


def unlimited_polymorphic_cpp_type() -> CppType:
    """The C++ type of a ``CLASS(*)`` entity (F2018 R703).

    Unlimited polymorphic has NO declared type: the object's type is its
    dynamic type, and every observation of it (a SELECT TYPE guard, a value
    read inside a branch) is decided from the run-time type tag.  The
    representation is the runtime's tag-carrying descriptor
    (``runtime/f2c_class_desc.h``): it holds the value's address, the tag
    that names the dynamic type, and the CHARACTER length.  It must never be
    an intrinsic type: the IMPLICIT first-letter rule used to answer
    ``class(*) :: x`` with REAL (X → real), which made a SELECT TYPE guard on
    it silently pick a branch.

    A ``KIND_POLY`` template type rather than a named type, so no layer can
    mistake it for a derived type: a ``CppNamedType`` would be looked up in
    the derived-type tables and be answered as one.
    """
    from alforce.cpp_ir.cpp_types import CppTemplateType, KIND_POLY
    return CppTemplateType(kind=KIND_POLY, name="f2c::poly")


def poly_tag_for_cpp_type(cpp_type: Optional[CppType]) -> Optional[Tuple[str, int]]:
    """The dynamic-type TAG spelling for a DECLARED C++ type, and its KIND.

    The tag is what names a value's dynamic type in the ``class(*)``
    descriptor (``runtime/f2c_class_desc.h``).  Two sites must agree on it or
    no guard can match: the site that PUTS a value into the descriptor (its
    declared type is the value's dynamic type there — a value can only be
    stored as the type it has) and the SELECT TYPE guard that COMPARES
    (``poly_tag_for_guard_spec`` below).  Both therefore spell the token
    through ONE table, keyed by the Fortran type's CATEGORY and KIND rather
    than by the C++ type: ``integer(1)`` and ``logical(1)`` are the same C++
    type (``int8_t``), so a token derived from the C++ spelling alone would
    conflate them.

    KIND is Fortran's kind number, which is also the storage width in bytes
    for every category but COMPLEX (whose kind is its REAL components'
    width, not its own size).  The returned KIND is what a guard compares.
    ``None`` for a type this build cannot tag (unlimited polymorphic itself,
    a procedure designator, ...).
    """
    from alforce.cpp_ir.cpp_types import (
        CppFundamentalType, CppNamedType, CppArrayType, CppStringType,
        is_integer_cpp_type, is_float_cpp_type, is_complex_cpp_type,
        is_logical_cpp_type,
    )
    if isinstance(cpp_type, CppArrayType):
        # An array's dynamic type is its ELEMENT's (F2018 7.3.2.2: one type
        # for the whole array).
        return poly_tag_for_cpp_type(cpp_type.element_type)
    from alforce.cpp_ir.cpp_types import CppTemplateType as _CT, \
        KIND_PTR_ARRAY as _KPA, KIND_SCALAR_PTR as _KSP, \
        KIND_CLASS_DESC as _KCD, KIND_POLY as _KPOLY
    if isinstance(cpp_type, _CT):
        # A WRAPPED entity's dynamic type is its ELEMENT's: ``ptr_array<t>``
        # is a POINTER to ``t`` objects, ``scalar_ptr<t>`` one designated
        # ``t``, and ``class_desc<t>`` the finite descriptor whose DECLARED
        # type is ``t`` (its dynamic one is the tag it carries, which a call
        # site confirms from the declaration).  ``class(*)``'s ``poly``
        # states no declared type and answers None.
        if cpp_type.kind in (_KPA, _KSP, _KCD):
            return poly_tag_for_cpp_type(cpp_type.element_type)
        if cpp_type.kind == _KPOLY:
            return None
    if isinstance(cpp_type, CppStringType):
        return _poly_intrinsic_tag("character", 1)
    if isinstance(cpp_type, CppNamedType):
        # The token names the DECLARATION, so it is spelled through the one
        # mangling authority — the same call the struct definition and every
        # other ``TYPE(x)`` reference use (compiler invariant 4).
        from alforce.abi.mangle import derived_type_name as _dtn
        return (f"f2c::poly_tag_derived<{_dtn(cpp_type.name.lower())}>()", 0)
    if isinstance(cpp_type, CppFundamentalType):
        size = int(cpp_type.size or 0)
        if is_integer_cpp_type(cpp_type):
            return _poly_intrinsic_tag("integer", size)
        if is_logical_cpp_type(cpp_type):
            return _poly_intrinsic_tag("logical", size)
        if is_complex_cpp_type(cpp_type):
            return _poly_intrinsic_tag("complex", size // 2)
        if is_float_cpp_type(cpp_type):
            return _poly_intrinsic_tag("real", size)
    return None


def poly_tag_for_guard_spec(spec: str, int_width: int = 4,
                            real_width: int = 4) -> Optional[Tuple[str, int]]:
    """The dynamic-type TAG spelling for a SELECT TYPE guard's type-spec.

    The guard side of ``poly_tag_for_cpp_type``; see that function for why
    the two must be one table.  ``spec`` is the guard's type-spec text
    (lowercase, e.g. ``integer``, ``real(8)``, ``character(*)``, ``mytype``).

    A kind the spec does not state is the DEFAULT kind (F2018 11.1.3.3: the
    type-spec is the guard's type, and an omitted kind means the default
    one) — measured: gfortran selects ``type is (integer(8))``, not
    ``type is (integer)``, for a ``class(*)`` holding an INTEGER(8).  A
    CHARACTER guard compares no kind: the LEN is not part of the type.
    """
    import re as _re
    text = _normalise_type_spec(spec)
    if not text:
        return None
    base, _, rest = text.partition("(")
    rest = rest.rstrip(")")
    categories = {
        "integer": "integer", "byte": "integer", "real": "real",
        "doubleprecision": "real", "double": "real", "complex": "complex",
        "logical": "logical", "character": "character",
    }
    category = categories.get(base)
    if category is None:
        if base in ("class", "type") or not base:
            return None
        # A derived-type guard.  ``poly_tag_derived`` is declared by the
        # generated header for every type it defines, so the tag is the type
        # name itself — the same spelling the STRUCT is declared with.
        return (f"f2c::poly_tag_derived<{base}>()", 0)
    if category == "character":
        return _poly_intrinsic_tag("character", 1)
    if category == "real" and base in ("doubleprecision", "double"):
        kind = 8
    elif rest:
        m = _re.match(r"\s*(?:kind\s*=\s*)?(\d+)", rest)
        if not m:
            return None
        kind = int(m.group(1))
        if category == "complex":
            # ``complex(8)`` names the kind, which is its components' width.
            pass
    else:
        kind = real_width if category in ("real", "complex") else int_width
    return _poly_intrinsic_tag(category, kind)


def poly_guard_cpp_type(spec: str, int_width: int = 4,
                        real_width: int = 4) -> Optional[CppType]:
    """The C++ type a SELECT TYPE guard's associate name takes.

    The ELEMENT type of the guard (a CHARACTER guard answers
    ``CppStringType`` with length 0: its length is the value's own, so the
    lowering binds an ``fstring_view`` rather than a fixed-length string).
    ONE table with ``poly_tag_for_guard_spec``: the type the branch binds and
    the token the guard compares must describe the same type, so they are
    derived from the same (category, kind).
    """
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppStringType
    parsed = poly_tag_for_guard_spec(spec, int_width, real_width)
    if parsed is None:
        return None
    _expr, kind = parsed
    text = _normalise_type_spec(spec)
    if text.startswith("character"):
        return CppStringType(length=0)
    if text.startswith("class(") or text.startswith("type("):
        return None
    categories = {
        "integer": "integer", "byte": "integer", "real": "real",
        "doubleprecision": "real", "double": "real", "complex": "complex",
        "logical": "logical",
    }
    base = text.split("(", 1)[0]
    category = categories.get(base)
    if category is None:
        return CppNamedType(name=base)
    if category == "integer":
        return CppFundamentalType(f"f2c_i{kind}", kind)
    if category == "real":
        return CppFundamentalType(
            fortran_scalar_cpp_name(f"REAL*{kind}"),
            fortran_scalar_size(f"REAL*{kind}"),
        )
    if category == "logical":
        return CppFundamentalType(f"f2c_l{kind}", kind)
    return CppFundamentalType(
        fortran_scalar_cpp_name(f"COMPLEX*{kind * 2}"),
        fortran_scalar_size(f"COMPLEX*{kind * 2}"),
    )


def _normalise_type_spec(spec: str) -> str:
    """A type-spec text with all whitespace removed and lower-cased."""
    import re as _re
    return _re.sub(r"\s+", "", (spec or "").lower())


#: The C++ storage type of each (category, kind) a tag can name.  COMPLEX is
#: keyed on its KIND (its REAL component width), so its storage name carries
#: twice that number — ``complex(4)`` is ``f2c_c8``.
_POLY_CATEGORY_STORAGE = {
    "integer": ("poly_integer", "f2c_i{w}"),
    "real": ("poly_real", "f2c_r{w}"),
    "complex": ("poly_complex", "f2c_c{w}"),
    "logical": ("poly_logical", "f2c_l{w}"),
    "character": ("poly_character", "f2c::fstring_dyn"),
}


def _poly_intrinsic_tag(category: str, kind: int) -> Optional[Tuple[str, int]]:
    """Spell ``poly_tag_scalar<storage, category, kind>()`` for one type."""
    entry = _POLY_CATEGORY_STORAGE.get(category)
    if entry is None:
        return None
    enumerator, storage = entry
    if category == "character":
        return (f"f2c::poly_tag_scalar<{storage}, f2c::{enumerator}, "
                f"{kind}>()", kind)
    if kind not in (1, 2, 4, 8, 10, 16):
        return None
    if category in ("real", "complex"):
        key = f"REAL*{kind}" if category == "real" else f"COMPLEX*{kind * 2}"
        cpp_name = _BASE_MAP.get(key)
        if cpp_name is None:
            return None
        return (f"f2c::poly_tag_scalar<{cpp_name}, f2c::{enumerator}, "
                f"{kind}>()", kind)
    return (f"f2c::poly_tag_scalar<{storage.format(w=kind)}, "
            f"f2c::{enumerator}, {kind}>()", kind)


def procedure_designator_cpp_type() -> CppPointerType:
    """The C++ type of a procedure DESIGNATOR (a name whose value is an entry
    point, not data).

    A procedure designator has no Fortran VALUE type: ``CALL cb(x)`` and
    ``call consume(cb)`` both name the procedure ``cb`` itself, and a
    reference to it is a code address.  The type that models one is the
    opaque ``void*`` of the Fortran ABI's call convention
    (``abi/arg_classes.py`` ``external_dummy`` / ``external_func``,
    ``abi/call_lowering.py`` ``_wrap_external_func`` /
    ``_wrap_external_dummy``).  This is where the SEMANTIC producers that
    have to name it read it from — ``derived_type_member_to_cpp_member``
    for a procedure-pointer component, and the semantic-typing pass for a
    PROCEDURE(iface) dummy forwarded as an actual — so the two cannot spell
    it differently.  (Other places build the same ``void*`` for their own,
    unrelated reasons — the ISO_C_BINDING ``C_PTR`` mapping and a
    CHARACTER temporary's declaration — and are not this entity.)

    Deliberately NOT a function-pointer type: Fortran's interface name pins
    down no signature the ABI uses (a call goes through the callee's own
    lowered declaration, ``call_lowering``), so a narrower C++ type would
    invent a signature — the same reason the component mapping documents.

    ``is_proc_designator`` carries the entity explicitly.  The rendered text
    is the same ``void*`` the ISO_C_BINDING ``C_PTR`` maps to, and the two
    are NOT the same type — a ``C_PTR`` actual must not compare equal to a
    procedure dummy in a generic dispatch — so the identity is stated here
    rather than inferred from the shape (``hir.type_identity``).
    """
    return CppPointerType(pointee_type=CppFundamentalType("void", 0),
                          is_proc_designator=True)


def _init_value_is_array(init_value: Any) -> bool:
    """True when a component's declared default denotes an ARRAY, not a scalar.

    Two authorities, in order:

    * the HIR node's resolved type, when this pass runs after expression
      typing (a whole-array name, an operator over arrays);
    * otherwise the CALL's own CLASS — ``src/intrinsics`` states which
      intrinsics return an array from the call alone
      (``ARRAY_TRANSFORM_INTRINSICS``; ``MOLD_TYPED_TRANSFORM_INTRINSICS`` is
      a rank-one array exactly when its SIZE argument is written, F2018
      16.9.209).  Needed because ``TypeDeclPass`` runs BEFORE
      ``ExprTypeResolutionPass``, so a transform's node carries no type yet
      (measured: ``character :: c(3) = transfer('abc','z',3)``,
      gfortran.dg/pr83864.f90).
    """
    t = getattr(init_value, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        return True
    # The two shapes are recognized by the attributes that DEFINE them, not
    # by their HIR types: this module sits below the HIR layer and must not
    # import it (the layer contract).  An array constructor carries its
    # ac-value list; a transform call carries ``is_intrinsic``.
    if getattr(init_value, 'elements', None) is not None:
        return True
    if getattr(init_value, 'is_intrinsic', False):
        from alforce.intrinsics import (ARRAY_TRANSFORM_INTRINSICS as _AT,
                                    MOLD_TYPED_TRANSFORM_INTRINSICS as _MT)
        name = (getattr(init_value, 'name', '') or "").upper()
        if name in _MT:
            return len(getattr(init_value, 'args', ()) or ()) > 2
        if name in _AT:
            return True
    return False


def derived_type_member_to_cpp_member(member: Any, flags: Optional[TypeMappingFlags] = None,
                                      resolve_bound: Optional[Callable[[str], Optional[int]]] = None,
                                      diagnose: Optional[Callable[[str, Any, Any], None]] = None,
                                      resolve_proc_init: Optional[Callable[[str], Optional[str]]] = None,
                                      render_init: Optional[Callable[[Any, Any], Optional[str]]] = None,
                                      proc_null_init: bool = False,
                                      proc_default_name: str = "",
                                      resolve_type_name: Optional[Callable[[str], str]] = None
                                      ) -> Optional[CppStructMember]:
    """Map one derived-type member to a ``CppStructMember``.

    ``member`` exposes the fields shared by ``TypeMember`` (AST, from the
    parser) and ``HirStructureMember`` (HIR): ``name``, ``var_type``,
    ``kind``, ``char_len``, ``dimension``, ``initial_value``, ``is_pointer``.
    The mapping is identical for both representations, so it lives here in the
    type-mapping authority instead of being duplicated in ``TypeDeclPass``
    (converted modules) and ``ModuleUsePass`` (external modules whose
    derived-type definition stays native Fortran).

    ``resolve_bound(name)`` folds a symbolic bound to its integer value.  It
    is optional because this function has no symbol table: a caller that has
    one (``TypeDeclPass`` via ``ctx``, ``ModuleUsePass`` via its export set)
    passes a resolver so ``real :: a(1:n)`` emits ``a[4]`` for a PARAMETER
    ``n``.  Returning ``None`` keeps the symbolic form, which is only usable
    when the name is in scope at the declaration site — for a struct emitted
    into a header it usually is not.

    ``diagnose(member_name, bound, detail)`` reports a bound that could NOT be
    folded.  A struct member's extent text is emitted into a HEADER, where a
    unit-local or dummy name is not in scope, so leaving the symbol in place
    produces a header that cannot compile — a silent degradation, not a
    fallback.  This function reports it instead of guessing; callers that can
    reach a diagnostic channel pass ``diagnose``, and callers that cannot
    import this module still get the report through the fallback below.

    ``resolve_proc_init(name)`` answers which MODULE owns the procedure a
    procedure-pointer component's default initializer names
    (``procedure(iface), pointer :: p => proc``); the owning module is not
    decidable from the member alone (the target may be USE-imported), so this
    function asks a caller that has a symbol table — exactly the shape of
    ``resolve_bound``.  The address itself is then spelled by the ABI symbol
    authority (``named_procedure_address``).  ``None`` (no resolver) leaves
    the member with no initializer, as before.

    ``proc_null_init`` / ``proc_default_name`` are the two ``proc-component-init``
    FORMS (F2018 R742) of this component's declared default — ``=> null()``
    and ``=> proc`` — already CLASSIFIED by the caller, because classifying
    which one a declaration spells is a question about Fortran node shapes
    and this module holds no Fortran knowledge (the IR layer-separation
    table, AGENTS.md §0).  They arrive as plain data (``src/hir/nodes`` owns
    the readers: ``is_null_init`` / ``proc_init_name``); a caller that
    supplies neither leaves a procedure-pointer component with no
    initializer.

    ``render_init(minit, cpp_elem)`` renders the member's default
    initializer — a constant expression (F2018 R742 ``component-init`` /
    7.5.4.2), whose ONE renderer is ``src/param_expr.resolve_hir_param_expr``.
    It is the caller's, for the same reason ``resolve_bound`` is: this
    function has no constant table and no scope to fold one in.  A caller
    that supplies none leaves every declared default unrendered, which the
    diagnostic below reports rather than passing off as a default-constructed
    component.

    The member name is lower-cased on output so a native-Fortran ``TYPE``
    block and a converted ``TYPE`` block emit byte-identical ``struct`` field
    names (Fortran names are case-insensitive).

    ``resolve_type_name(name)`` answers which DECLARED type a ``TYPE(alias)``
    member denotes when the alias came from a USE-rename (F2018 11.2.2).  It
    is the caller's for the same reason ``resolve_bound`` is: which alias a
    unit bound is a property of that unit's USE statements, which this module
    cannot see.  Without a resolver the written spelling is used as-is.
    """
    from alforce.cpp_ir.cpp_types import CppTemplateType, KIND_PTR_ARRAY, KIND_DESC_ARRAY, KIND_SCALAR_PTR, KIND_CLASS_DESC
    from alforce.cpp_ir.nodes import CppStructMember

    var_type = (member.var_type or "").upper()
    cpp_elem: CppType
    if var_type.startswith("PROCEDURE"):
        # Procedure-pointer component (F2018 R741/R742): test-drive's
        # ``procedure(collect_interface), pointer, nopass :: collect =>
        # null()``.  Its value IS a code address, so the C++ member is the
        # same opaque ``void*`` the procedure-dummy convention already passes
        # across the ABI (abi/arg_classes.py ``external_dummy`` /
        # ``external_func``): a component assigned from, or handed to, a
        # ``procedure(iface)`` dummy then transfers with no conversion, and
        # ``null()`` is a null pointer.  Typing it as anything narrower would
        # invent a signature the interface name alone does not pin down.
        #
        # The component's DEFAULT must survive object creation, not just
        # ``null()``:
        #
        #   procedure(iface), pointer :: p => proc
        #
        # makes ``p`` hold ``proc``'s code address in every object of the type
        # that was not otherwise initialized (F2018 7.5.4.4 / 8.5.16), and a
        # callee may rely on it — 016-json-fortran's ``json_initialize``
        # assigns ``parse_value`` only inside ``if (present(parser_mode))``,
        # so ``json_parse_file`` (which passes no parser_mode) reaches the
        # declared default.  Emitting only ``nullptr``/nothing left the member
        # a null ``void*`` and every such call jumped through address 0
        # (measured: 55/56 cases SIGSEGV).
        #
        # The two spellings are the two initializer SHAPES Fortran allows a
        # procedure-pointer component: the ``NULL()`` intrinsic (a null
        # pointer) and a procedure NAME (its code address).  For the name,
        # ``resolve_proc_init`` answers which MODULE owns it — the member
        # alone cannot (the target may be USE-imported) — and the address is
        # then spelled by the ABI symbol authority, the same one a call
        # through the component reaches.
        proc_init = None
        init = None
        init_expr = None
        if proc_null_init:
            init = "nullptr"
        elif proc_default_name:
            proc_mod = (resolve_proc_init(proc_default_name)
                        if resolve_proc_init is not None else None)
            if proc_mod is not None:
                from alforce.abi.call_lowering import named_procedure_address
                init_expr = named_procedure_address(proc_default_name,
                                                    proc_mod)
                proc_init = (proc_mod, proc_default_name)
        return CppStructMember(
            name=member.name.lower(),
            type=procedure_designator_cpp_type(),
            array_extents=[], init=init, init_expr=init_expr,
            proc_init=proc_init,
            is_proc_component=True,
            nopass=bool(getattr(member, 'nopass', False)),
            pass_arg=str(getattr(member, 'pass_arg', '') or '').lower(),
            proc_iface=var_type[len("PROCEDURE("):-1].strip().lower()
                       if var_type.endswith(")") else "")
    # ISO_C_BINDING's C_PTR / C_FUNPTR are TYPE(...) in the source but they
    # are not derived types: ``fortran_to_cpp_type`` maps them to the opaque
    # C pointer (see there).  Reading the written shape alone sent them to
    # ``derived_type_name`` and the header declared a struct member of type
    # ``c_ptr`` — a type no layer defines (gap_dg_c_ptr_tests_18,
    # gap_dg_init_flag_17).  The exclusion asks the SAME mapping this module
    # already holds rather than adding a second name table.
    _type_arg = (var_type[5:-1].strip().upper()
                 if var_type.startswith("TYPE(") and var_type.endswith(")")
                 else "")
    if _type_arg and _type_arg not in ISO_C_POINTER_TYPE_NAMES:
        # Nested derived-type member: the element struct name comes from the
        # ABI authority so it matches the referenced struct definition.
        from alforce.abi.mangle import derived_type_name
        _declared = member.var_type[5:-1].strip().lower()
        # A USE-rename alias denotes the DECLARED type (F2018 11.2.2: the
        # alias is the same entity) and the struct is emitted under the
        # declared name, so the alias must be resolved before the ABI
        # spelling — the same rule the DECLARATION path applies
        # (``TypeDeclPass._map``).  Without it a member declared through an
        # alias named a struct no header defines (measured:
        # gap_dg_allocate_with_source_24's
        # ``type(string_t), dimension(:)`` with
        # ``use iso_varying_string, string_t => varying_string`` emitted
        # ``f2c::array<string_t, 1>``).
        if resolve_type_name is not None:
            _declared = resolve_type_name(_declared) or _declared
        cpp_elem = CppNamedType(
            name=derived_type_name(_declared))
    else:
        # A DEFERRED-LENGTH CHARACTER member (``character(len=:), allocatable
        # :: c(:)``) states its length at ALLOCATE time, so its element type is
        # the owning dynamic-width string.  The declaration carries no length
        # (``char_len`` 0), and mapping that literally gave ``fstring<1>`` — a
        # one-character value with no ``resize(n)``, which the ALLOCATE form
        # ``allocate(character(len=255) :: c(0))`` lowers to.  The same test
        # the scalar ALLOCATABLE branch below applies to the same declaration
        # (``var_type == "CHARACTER" and char_len <= 0``), applied at the
        # ELEMENT so the array path and the scalar path agree.
        # The same is true of a POINTER component: ``character(len=:),
        # pointer :: p(:)`` states no length either — its LEN is the
        # TARGET's on each association (F2018 7.4.4.2), which the pointer
        # container records (see ``ptr_array_element_type``).
        _deferred_char = (var_type == "CHARACTER"
                          and (member.is_allocatable or member.is_pointer)
                          and (member.char_len or 0) <= 0)
        ft = FortranType.from_decl(member.var_type, member.kind,
                                   member.char_len, deferred=_deferred_char)
        try:
            cpp_elem = fortran_to_cpp_type(ft, flags)
        except PipelineError as exc:
            # A member whose declared type this layer cannot map (a
            # type-spec that is not a valid component declaration and still
            # reached the HIR) is a DIAGNOSTIC, not a Python traceback
            # escaping the pipeline: the struct cannot be emitted with that
            # member, so report it through the same channel the
            # bound/initializer diagnoses below use and drop the member.
            # Without a diagnose callback the caller has no reporting
            # contract, so the error still propagates.
            if diagnose is None:
                raise
            diagnose(member.name, str(exc),
                     getattr(member, 'source_loc', None))
            return None

    # Extents, built the same way as the non-member array path above: the
    # shape is the bound *difference plus one* (F2018 8.5.8.3), and a bound
    # may be a SYMBOL rather than a number — `a(1:n)` with `n` an INTEGER,
    # PARAMETER parses to `[1, "n"]`.  Folding only numeric bounds left
    # `extents` empty for a symbolic one, which silently degraded the member
    # to a SCALAR while the use site kept emitting `v.a(i)` (F14).  Mirroring
    # the sibling path keeps one rule for both: a literal stays a literal, and
    # a symbol is emitted as the arithmetic expression textually (the emitter
    # renders the folded constant, and the constant's value lives in the
    # symbol table).
    extents: List[str] = []
    for d in (member.dimension or []):
        if isinstance(d, list) and len(d) >= 2:
            lo, hi = d[0], d[-1]
            if isinstance(lo, dict):
                lo = lo.get('value', lo)
            if isinstance(hi, dict):
                hi = hi.get('value', hi)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                extents.append(nonneg_extent(str(int(hi) - int(lo) + 1)))
            elif str(hi).strip() in (":", "*") or str(lo).strip() in (":", "*"):
                # Deferred shape (``a(:)`` / ``a(0:*)``): the extent is carried
                # by the runtime (f2c::arr / the ABI descriptor), so record the
                # unknown-extent sentinel the ALLOCATABLE/POINTER branch reads.
                extents.append("0")
            else:
                lo_sym = _fold_bound(lo, resolve_bound)
                hi_sym = _fold_bound(hi, resolve_bound)
                if isinstance(lo_sym, int) and isinstance(hi_sym, int):
                    extents.append(nonneg_extent(str(hi_sym - lo_sym + 1)))
                else:
                    # A bound that did not fold.  Emitting it as raw symbolic
                    # text (the sibling non-member array path does exactly
                    # that) is WRONG here: that path declares a plain array
                    # inside the unit where the symbol is in scope, whereas a
                    # struct member's extent text is emitted into a header —
                    # a unit-local PARAMETER or a dummy name is not in scope
                    # there, so the header cannot compile.  Report it rather
                    # than emit a member whose declaration is unusable.
                    if diagnose is not None:
                        diagnose(member.name,
                                 f"dimension bound [{lo_sym!r}:{hi_sym!r}]",
                                 getattr(member, 'source_loc', None))
                    continue
        elif isinstance(d, list) and len(d) == 1:
            if str(d[0]).strip() in (":", "*"):
                # Deferred shape recorded as a one-element dimension.
                extents.append("0")
                continue
            folded = _fold_bound(d[0], resolve_bound)
            if not isinstance(folded, int):
                # A genuinely unresolvable extent (not a deferred shape).  The
                # member cannot name it in a header, and the ALLOCATABLE path
                # below must not be entered by accident — it would silently
                # turn an unresolved bound into an unknown-extent member.
                if diagnose is not None:
                    diagnose(member.name, f"dimension bound [{folded!r}]",
                             getattr(member, 'source_loc', None))
                continue
            extents.append(str(folded))
        elif isinstance(d, (int, float)):
            extents.append(str(int(d)))

    if member.is_pointer:
        from alforce.abi.types import type_to_string
        from alforce.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly
        elem_name = type_to_string(cpp_elem)
        if _is_poly(cpp_elem) and extents:
            # ``class(*), pointer :: p(:)`` — the unlimited-polymorphic ARRAY
            # is already its own descriptor (value, dynamic type, shape:
            # ``runtime/f2c_class_desc.h``); ``ptr_array<poly>`` would be a
            # container of descriptor OBJECTS, one per element, which is not
            # what the Fortran declaration means.
            return CppStructMember(
                name=member.name.lower(),
                type=CppArrayType(element_type=cpp_elem,
                                  extents=list(extents) or ["0"],
                                  lower_bounds=["1"] * (len(extents) or 1)),
                array_extents=[], init=None)
        if _is_poly(cpp_elem):
            # ``class(*), pointer :: p`` — ``f2c::poly`` is already the
            # association descriptor.
            return CppStructMember(name=member.name.lower(), type=cpp_elem,
                                   array_extents=[], init=None)
        ptr_type: CppType
        if extents:
            # Array POINTER component — the runtime owning array pointer.
            # A CHARACTER element whose LEN is a runtime value is stored as
            # packed characters, exactly as it is for a pointer VARIABLE
            # (one rule, both declaration sites — see
            # ``ptr_array_element_type``).
            _len_deferred = ptr_array_element_char_len_deferred(cpp_elem)
            cpp_elem = ptr_array_element_type(cpp_elem)
            elem_name = type_to_string(cpp_elem)
            ptr_type = CppTemplateType(kind=KIND_PTR_ARRAY,
                                       name=ptr_array_type_name(elem_name, rank=len(extents)),
                                       element_type=cpp_elem,
                                       rank=len(extents),
                                       char_len_deferred=_len_deferred)
        elif isinstance(cpp_elem, CppStringType) \
                and not (isinstance(member.char_len, int)
                         and member.char_len > 0):
            # CHARACTER POINTER component whose LEN is not a compile-time
            # constant (``character(:), pointer :: a`` and
            # ``character(len=n), pointer :: a``).  The association carries
            # the target's address AND length (F2018 7.4.4.2/9.7.2), so the
            # member is the (address, length) view — the same choice
            # ``DeclResolutionPass`` makes for the identical declaration as a
            # variable.  ``scalar_ptr<fstring<1>>`` both OWNS its element
            # (a copy, not an association) and is the wrong width.
            ptr_type = CppStringType(
                length=0,
                deferred=bool(member.is_pointer and member.char_len <= 0),
                pointer_view=True,
                char_kind=char_kind_of(cpp_elem))
        else:
            # SCALAR POINTER component (``integer, pointer :: q``) — the same
            # ``f2c::scalar_ptr<T>`` a scalar POINTER *variable* becomes in
            # DeclResolutionPass, so ``nullify(x%q)`` / ``x%q => t`` lower to
            # the identical representation at both sites.  Without this the
            # member fell through to its bare element type (``f2c_i4 q``),
            # which is not disassociable and cannot accept a null assignment.
            #
            # A POLYMORPHIC one (``class(t), pointer``) takes the descriptor
            # that carries its DYNAMIC type, because that is what a SELECT
            # TYPE guard asks of it — see the ALLOCATABLE branch below, which
            # states the same rule.
            if getattr(member, 'is_polymorphic', False):
                ptr_type = CppTemplateType(
                    kind=KIND_CLASS_DESC,
                    name=class_desc_type_name(elem_name),
                    element_type=cpp_elem)
            else:
                ptr_type = CppTemplateType(kind=KIND_SCALAR_PTR,
                                           name=scalar_ptr_type_name(elem_name),
                                           element_type=cpp_elem)
        return CppStructMember(name=member.name.lower(), type=ptr_type,
                               array_extents=[], init=None)

    if member.is_allocatable and not extents:
        # SCALAR ALLOCATABLE component (``integer, allocatable :: idata``,
        # ``type(error_type), allocatable :: error``).  Same rule as the
        # variable path in DeclResolutionPass: the component is a descriptor
        # whose ALLOCATE/DEALLOCATE/ALLOCATED state the body operates on, not
        # a value, so it takes the owning scalar descriptor.  Left as the bare
        # element type it had no ``resize``/``deallocate`` and no ``->``, so
        # ``ALLOCATE(v%m)`` and ``ALLOCATED(v%m)`` did not compile — and,
        # worse for a mixed build, the member's BYTES were the element's
        # rather than the descriptor's, so a native Fortran caller stepping
        # an array of this type wrote over the neighbouring element
        # (gfortran allocates a whole extra pointer slot per scalar
        # ALLOCATABLE component: measured 16B for {integer, allocatable :: x;
        # integer :: y} against the 8B of the fields alone).
        #
        # NOTE: this AST-side helper is NOT the producer of a converted
        # struct member — the HIR path (``bound_unit`` via
        # ``lowering.bound_array.decl_cpp_type``) is, and that is where the
        # reference compilers' SPLIT record storage for a deferred-length
        # CHARACTER component is modelled (``f2c::char_component_storage``
        # plus the ``f2c::char_component_ref`` adapter).  No production
        # caller reaches this helper; it exists beside the unit contract
        # that pins the standalone-variable descriptor shape, so it keeps
        # spelling the contiguous ``f2c::fortran_char`` for a deferred
        # CHARACTER member.  Do not grow a second component-storage rule
        # here — that would be the parallel route the authority forbids.
        #
        # WHICH CHARACTER members are deferred is read off the member's own
        # declaration: a fixed-length one always carries its length
        # (``character(len=8), allocatable :: x`` → char_len 8), so a length
        # that is not a positive compile-time literal on an ALLOCATABLE
        # member can only be the deferred ``LEN=:``.  ``cpp_elem`` cannot
        # answer this — built from ``from_decl`` without the deferred marker
        # it is an ``fstring<1>`` for a deferred member, which is why the
        # component was typed as a one-character string and its assignment
        # reallocated nothing.
        from alforce.abi.types import type_to_string
        from alforce.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly
        if _is_poly(cpp_elem):
            # ``class(*), allocatable`` — its own descriptor (see the
            # pointer branch above).
            return CppStructMember(name=member.name.lower(), type=cpp_elem,
                                   array_extents=[], init=None)
        if var_type == "CHARACTER" and (member.char_len or 0) <= 0:
            alloc_type: CppType = CppStringType(
                length=0, deferred=True, allocatable=True)
        elif getattr(member, 'is_polymorphic', False):
            # ``class(t), allocatable`` — a POLYMORPHIC entity's declared type
            # is ``t``, but its DYNAMIC type may be any extension, and that is
            # what a SELECT TYPE guard asks.  The scalar descriptor carrying
            # the tag beside the object is therefore the component's type
            # (``runtime/f2c_class_desc.h``); the ALLOCATE / intrinsic
            # assignment / pointer-association operations are the same ones
            # ``scalar_ptr`` implements, so nothing else about the component
            # changes.  Its two words are also the native layout for this
            # declaration (DWARF: 16 bytes, ``{data, vptr}``).
            alloc_type = CppTemplateType(
                kind=KIND_CLASS_DESC,
                name=class_desc_type_name(type_to_string(cpp_elem)),
                element_type=cpp_elem)
        else:
            alloc_type = CppTemplateType(
                kind=KIND_SCALAR_PTR,
                name=scalar_ptr_type_name(type_to_string(cpp_elem)),
                element_type=cpp_elem)
        return CppStructMember(name=member.name.lower(), type=alloc_type,
                               array_extents=[], init=None)

    if member.is_allocatable and extents:
        # ALLOCATABLE array member (deferred shape, ``member(:)``): the
        # extent is unknown at compile time, so the member is the runtime
        # owning array ``f2c::arr<T, N>`` (resizable via ``.resize(...)``,
        # freed by its own storage).  A raw C array or ``T member[:]``
        # would be ill-formed.  The unknown extent is recorded as ``"0"``
        # and the struct member is emitted WITHOUT a C-array suffix
        # (``array_extents=[]``) — the arr type itself carries the shape.
        from alforce.abi.types import type_to_string
        from alforce.cpp_ir.cpp_types import is_poly_cpp_type as _is_poly
        if _is_poly(cpp_elem) or getattr(member, 'is_polymorphic', False):
            # A POLYMORPHIC array component — ``class(*), allocatable :: a(:)``
            # or ``class(t), allocatable :: a(:)`` — is the tag-carrying ARRAY
            # descriptor (see the pointer branch above): one dynamic type for
            # the whole array (F2018 7.3.2.2), with the DECLARED element type
            # recorded for the finite form (``abi.types.type_to_string``
            # spells ``f2c::poly_array<N, t>``).  Leaving the finite form as
            # the monomorphic mirror kept its elements' dynamic type out of
            # the struct entirely, so a guard or an ALLOCATE through the
            # component had no tag to read (measured:
            # gap_dg_intent_out_22's ``c(i)%ta``).
            _pel = cpp_elem
            if getattr(member, 'is_polymorphic', False) and not _is_poly(cpp_elem):
                from alforce.type_mapping import class_desc_type_name as _cdtn
                from alforce.cpp_ir.cpp_types import KIND_CLASS_DESC as _KCDm
                _pel = CppTemplateType(
                    kind=_KCDm,
                    name=_cdtn(type_to_string(cpp_elem)),
                    element_type=cpp_elem)
            return CppStructMember(
                name=member.name.lower(),
                type=CppArrayType(element_type=_pel,
                                  extents=list(extents) or ["0"],
                                  lower_bounds=["1"] * (len(extents) or 1)),
                array_extents=[], init="{}")
        elem_name = type_to_string(cpp_elem)
        if flags is not None and flags.mixed_build:
            # Mixed build — the derived type's memory layout is the Fortran
            # compiler's ABI, not an internal alforce choice: a native
            # ALLOCATABLE component is a compiler array descriptor (64B
            # gfortran / 88B ifx rank-1), and converted code addressing an
            # array of this type (module variable, argument) steps elements
            # at the Fortran stride.  An ``f2c::arr`` member (32/40B) shrinks
            # the struct, so element i>=2 writes land inside the previous
            # element's descriptor and corrupt it — the native caller's
            # DEALLOCATE then frees a garbage pointer
            # (gap_derived_type_alloc_array_elem).  ``f2c::fortran_array``
            # is the byte-exact descriptor mirror (the same type module-level
            # ALLOCATABLE arrays already use) and exposes the same
            # operator()/resize/deallocate/slice API the lowering emits, so
            # every existing member operation keeps its generated spelling.
            # ``init="{}"`` is the other half of that declaration: a
            # descriptor's fields ARE the object's allocation state, and an
            # ALLOCATABLE component of an object that has not been allocated
            # is UNALLOCATED (F2018 7.4.4.1).  ``fortran_array`` has no
            # user-written default constructor, so without it a body-local of
            # this type starts with an indeterminate data pointer and its
            # first ``resize``/``resize_like`` frees that garbage
            # (``_resize_impl`` → ``deallocate()`` → ``std::free(data)``).
            # The NOT-mixed branch below states the same rule for the same
            # reason; the two branches differ only in which descriptor type
            # the native side's layout forces.
            is_alloc_contig = bool(
                member.is_allocatable
                and not member.is_pointer
                and not (isinstance(cpp_elem, CppStringType) and cpp_elem.deferred)
            )
            desc_type = CppTemplateType(
                kind=KIND_DESC_ARRAY,
                name=fortran_descriptor_type_name(elem_name, len(extents), alloc_contiguous=is_alloc_contig),
                element_type=cpp_elem)
            return CppStructMember(name=member.name.lower(), type=desc_type,
                                   array_extents=[], init="{}")
        # NOT-mixed build: the member is the SAME owning descriptor
        # (``owning_descriptor`` → ``f2c::array<T, N, f2c::abi>``), for the
        # reason the mixed-build branch above states plus one of its own: the
        # member's C++ object IS what a caller hands over when the component
        # is an ACTUAL.  F2018 15.5.2.4 makes an ALLOCATABLE dummy the actual
        # itself, so ``call shove(a%c)`` must forward ``a.c``'s own
        # descriptor.  Declared as the ``f2c::arr`` container the object is
        # not a descriptor at all, so ``f2c_arg(a.c)`` could only cross the
        # ABI as its element buffer while the callee's ALLOCATE/DEALLOCATE
        # acted on a foreign block (measured: ``sysmalloc`` assertion, exit
        # 134, with the caller's component keeping its stale size).  The
        # descriptor is what ``f2c_arg``'s ``is_abi_descriptor`` overload
        # forwards by ADDRESS, so the call site needs no rule of its own.
        # A local ALLOCATABLE array already declares this way
        # (``DeclResolutionPass`` sets the same flag on it); this is the
        # component's declaration, and it must not drift from it.
        #
        # ``init="{}"`` is that same declaration's OTHER half, and it is not
        # optional: the descriptor's fields are the object's allocation
        # state, and an ALLOCATABLE component of an object that has not been
        # allocated is UNALLOCATED (F2018 7.4.4.1).  ``fortran_array`` has no
        # user-written default constructor, so ``holder_t h;`` would leave
        # ``h%c``'s data pointer INDETERMINATE — and the first
        # ``f2c::resize_like`` on it frees that garbage
        # (``_resize_impl`` → ``deallocate()`` → ``std::free(data)``:
        # measured ``free(): invalid pointer``, exit 134, on
        # ``gap_allocate_source_specifier_unparsed_variant``).  The emitter
        # emits exactly this initializer for the local ALLOCATABLE array
        # whose declaration it owns (``owning_descriptor`` →
        # ``... = {};``), so the two spellings of one Fortran concept start
        # in one state.  It value-initializes (zeroes) the POD descriptor,
        # which is the unallocated state; nothing else is affected.
        arr_type = CppArrayType(
            element_type=cpp_elem,
            extents=["0"] * len(extents),
            owning_descriptor=True,
            alloc_contiguous=bool(
                member.is_allocatable
                and not member.is_pointer
                and not (isinstance(cpp_elem, CppStringType) and cpp_elem.deferred)
            ),
        )
        return CppStructMember(name=member.name.lower(), type=arr_type,
                               array_extents=[], init="{}")

    # The declaration a default initializer initializes is the member's
    # DECLARED type.  For an array component that is the array (element type
    # plus extents), not just the element: a scalar broadcast and an
    # element-wise expression both need the shape to render their element
    # list, and a transformational intrinsic whose result shape IS its mold
    # (``transfer('abcde', s)``, F2018 16.9.109) can only be folded with it.
    # The constant-expression fold reads the ELEMENT type for every kind
    # question, so passing the array keeps those answers unchanged.
    _init_target: CppType = cpp_elem
    if extents and not member.is_pointer and not member.is_allocatable:
        _init_target = CppArrayType(element_type=cpp_elem,
                                    extents=list(extents))
    init_str = (render_init(member.initial_value, _init_target)
                if render_init is not None and member.initial_value is not None
                else None)
    if init_str is not None and extents and init_str.lstrip()[:1] != "{" \
            and not _init_value_is_array(member.initial_value):
        # A component-init that is a SCALAR gives every element of an ARRAY
        # component that value (F2018 5.4.7 / 7.5.4.2 — the declared default
        # is the same rule an array constructor applies to a scalar value),
        # so it is stated as the element list the container's initializer
        # takes.  The folded scalar alone does not compile as a container
        # initializer: measured ``integer, dimension(2) :: c1 = 0`` emitted
        # ``c1 = 0;`` in the struct (gap_dg_bounds_check_24).
        #
        # An ARRAY-valued initializer is NOT broadcast: it already denotes
        # the whole component, and repeating it once per element turned
        # ``character :: c(3) = transfer('abc','z',3)`` into three copies of
        # the same call, each producing an ``arr<fstring<1>>`` where one
        # ``fstring<1>`` belongs (measured: gfortran.dg/pr83864.f90).  The
        # value's own resolved type is the authority for which case this is.
        try:
            _total = 1
            for _e in extents:
                _total *= int(_e)
        except (TypeError, ValueError):
            _total = 0
        if _total > 0:
            init_str = "{" + ", ".join([init_str] * _total) + "}"
    if (init_str is None and member.initial_value is not None
            and not member.is_pointer and not member.is_allocatable
            and diagnose is not None):
        # A non-pointer component's declared default IS a constant expression
        # (F2018 7.5.4.2), so an initializer this layer cannot fold is a
        # LIMITATION, not a legal "leave it default-constructed".  Emitting
        # the member without it would silently hold a different value than the
        # source declares — the silent default Compiler Invariant 8 forbids.
        # (POINTER/ALLOCATABLE components are excluded: their ``= NULL()`` /
        # deallocated state is the descriptor's own default, handled by the
        # branches above.)  Reported rather than guessed, with the
        # initializer's own source location when the HIR carries one.
        diagnose(member.name,
                 "default initializer (it is not a constant expression this "
                 "layer can fold)",
                 getattr(member.initial_value, 'source_loc', None))
    if extents:
        # An EXPLICIT-shape member array is a CONTAINER, exactly like the
        # ALLOCATABLE branch above (which already emits ``f2c::arr`` +
        # ``array_extents=[]``).  The raw C-array spelling (``f2c_r4 a[2][3]``)
        # is what forced every element access to the flat ``v.a[(i-1)][(j-1)]``
        # — the author's contract is that generated code spells an element the
        # way Fortran did, and no declaration may take that away.
        #
        # The struct layout is unchanged: ``farrs``'s ONLY member is the
        # element buffer (``T _buf[_total]{}``), so the member still occupies
        # exactly the declared bytes at the same offset — the property the
        # mixed-build ABI depends on.  It also takes a braced element list
        # (``= {1, 1, 0}``), which is why ``init_str`` is passed through
        # rather than dropped; the ALLOCATABLE branch has no initializer and
        # passes none.
        from alforce.abi.types import type_to_string
        elem_name = type_to_string(cpp_elem)
        arr_type = CppArrayType(
            element_type=cpp_elem,
            extents=list(extents),
        )
        return CppStructMember(name=member.name.lower(), type=arr_type,
                               array_extents=[], init=init_str)
    return CppStructMember(name=member.name.lower(), type=cpp_elem,
                           array_extents=extents, init=init_str)
