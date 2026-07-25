"""
ABI name mangling for Fortran → C++ translation.

Delegates to ``src.abi.target.DEFAULT_TARGET`` for keyword escaping
and name mangling.  Kept for backward compatibility — new code should
use ``AbiTarget`` directly (architecture audit M-5).
"""

from src.abi.target import DEFAULT_TARGET, CXX_KEYWORDS as _TK

# Re-export for backward compatibility
CXX_KEYWORDS = _TK


def safe_ident(name: str) -> str:
    """Escape a Fortran identifier if it conflicts with a C++ keyword."""
    return DEFAULT_TARGET.safe_ident(name)


def compiler_header_macros(compiler: str) -> list:
    """Return #define lines for compiler-specific macros."""
    if compiler == "ifort":
        return ['#define F2C_COMPILER_IFORT', '#define F2C_ABI_IFORT']
    return ['#define F2C_COMPILER_GFORTRAN', '#define F2C_ABI_GFORTRAN']
