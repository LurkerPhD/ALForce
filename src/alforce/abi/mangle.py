"""
ABI name mangling for Fortran → C++ translation.

Delegates to ``src.abi.target.DEFAULT_TARGET`` for keyword escaping
and name mangling.  Kept for backward compatibility — new code should
use ``AbiTarget`` directly (architecture audit M-5).
"""

from functools import lru_cache
from typing import List, Set

from alforce.abi.target import DEFAULT_TARGET, CXX_KEYWORDS as _TK

# Re-export for backward compatibility
CXX_KEYWORDS = _TK


@lru_cache(maxsize=65536)
def safe_ident(name: str) -> str:
    """Escape a Fortran identifier if it conflicts with a C++ keyword.

    Memoized: lowering calls this tens of millions of times per conversion
    with a small identifier vocabulary, so cache hits dominate.
    """
    return DEFAULT_TARGET.safe_ident(name)


@lru_cache(maxsize=65536)
def escape_intrinsic_ident(name: str) -> str:
    """Escape a Fortran data identifier for C++ keywords and intrinsic collisions."""
    from alforce.intrinsics import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES

    base = DEFAULT_TARGET.safe_ident(name.lower())
    if name.upper() in FORTRAN_INTRINSIC_TO_C or name.upper() in INTRINSIC_NAMES:
        if not base.endswith("_"):
            return base + "_"
    return base


@lru_cache(maxsize=65536)
def derived_type_name(name: str) -> str:
    """The C++ identifier a Fortran derived type is emitted under.

    The single entry point for "derived-type name → C++ type name": both the
    struct definition and every ``TYPE(x)`` reference resolve through it, so a
    derived type named like a C library struct tag (``file_handle``, ``stat``,
    ``timeval``) is escaped once, consistently.  See
    ``AbiTarget.derived_type_name`` for the rule and its measurement.
    """
    return DEFAULT_TARGET.derived_type_name(name)


def unique_suffix(base: str, used: Set[str]) -> str:
    """Disambiguate *base* against *used* by appending '_' until unique.

    The first candidate is ``base + "_"`` — the colliding name itself is
    treated as occupied, since it is the name being renamed away from.
    Same '_' suffix convention as ``safe_ident`` intrinsic collisions, so
    generated names stay greppable and consistent.  Used for file-scope
    name disambiguation (e.g. a SAVE local whose cpp_name collides with a
    same-file file-scope PARAMETER definition).
    """
    cand = base + "_"
    while cand in used:
        cand += "_"
    return cand



def abi_fwd_decl_name(name: str, module_name: str = "",
                      is_bind_c: bool = False) -> str:
    """Compute the C++ source-level symbol expression for a procedure fwd decl.

    Thin alias for ``AbiTarget.declared_symbol`` — the single authority for
    the definition/declaration spelling.  Kept because generated code must
    never regex-parse a rendered declaration string to recover the function
    name; this is the name used by ``emit_fwd_decl`` (emitter) and by
    forward-declaration deduplication (LowerToCppIRPass).
    """
    return DEFAULT_TARGET.declared_symbol(name, module_name, is_bind_c)


def compiler_header_macros(compiler: str, int_width: int = 4,
                           real_width: int = 4) -> List[str]:
    """Return #define lines for compiler-specific macros.

    No type-width flags are emitted: the generator resolves every bare
    INTEGER/REAL/LOGICAL/COMPLEX against these very widths and writes the
    explicit type name (f2c_i4/f2c_i8, f2c_r4/f2c_r8, ...), so the generated
    code never asks the runtime which configuration it is in.  ``int_width``
    and ``real_width`` stay in the signature because the caller derives the
    compiler identity and the widths together and this keeps the two
    authorities adjacent.
    """
    del int_width, real_width
    # Guarded, because the build ALSO passes these on the command line
    # (`-DF2C_ABI_GFORTRAN` …) and an unguarded `#define` of an already-defined
    # macro is a redefinition warning on every one of the ~6800 generated
    # translation units.  Guarding rather than dropping the command-line flags
    # keeps the generated file self-describing: a unit compiled outside the
    # build system still selects the right ABI.
    def _d(name: str) -> list:
        return [f'#ifndef {name}', f'#define {name}', '#endif']
    lines = []
    if compiler == "ifort":
        lines.extend(_d('F2C_COMPILER_IFORT') + _d('F2C_ABI_IFORT'))
    else:
        lines.extend(_d('F2C_COMPILER_GFORTRAN') + _d('F2C_ABI_GFORTRAN')
                     + _d('F2C_FC_GFORTRAN'))
    return lines
