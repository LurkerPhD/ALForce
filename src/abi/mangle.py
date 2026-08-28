"""
ABI name mangling for Fortran → C++ translation.

Delegates to ``src.abi.target.DEFAULT_TARGET`` for keyword escaping
and name mangling.  Kept for backward compatibility — new code should
use ``AbiTarget`` directly (architecture audit M-5).
"""

from functools import lru_cache

from src.abi.target import DEFAULT_TARGET, CXX_KEYWORDS as _TK

# Re-export for backward compatibility
CXX_KEYWORDS = _TK


@lru_cache(maxsize=65536)
def safe_ident(name: str) -> str:
    """Escape a Fortran identifier if it conflicts with a C++ keyword.

    Memoized: lowering calls this tens of millions of times per conversion
    with a small identifier vocabulary, so cache hits dominate.
    """
    return DEFAULT_TARGET.safe_ident(name)


def unique_suffix(base: str, used) -> str:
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

    BIND(C) procedures carry their bare C name; module procedures use the
    ``F2C_ABI_MODULE(module, name)`` macro; plain procedures use
    ``F2C_ABI_PROC(name)``.  This is the single source for the name used by
    ``emit_fwd_decl`` (emitter) and by forward-declaration deduplication
    (LowerToCppIRPass) — generated code must never regex-parse a rendered
    declaration string to recover the function name.
    """
    if is_bind_c:
        return name
    if module_name:
        return DEFAULT_TARGET.module_symbol(module_name, name)
    return DEFAULT_TARGET.proc_symbol(name)


def compiler_header_macros(compiler: str, int_width: int = 4, real_width: int = 4) -> list:
    """Return #define lines for compiler-specific macros and type-width flags."""
    lines = []
    if compiler == "ifort":
        lines.extend(['#define F2C_COMPILER_IFORT', '#define F2C_ABI_IFORT'])
    else:
        lines.extend(['#define F2C_COMPILER_GFORTRAN', '#define F2C_ABI_GFORTRAN',
                      '#define F2C_FC_GFORTRAN'])
    if int_width == 8:
        lines.append('#define F2C_INTEGER_IS_I8')
    if real_width == 8:
        lines.append('#define F2C_REAL_IS_DOUBLE')
    return lines
