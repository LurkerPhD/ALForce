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
