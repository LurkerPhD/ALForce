"""
ABI target descriptor — single source of truth for platform-specific conventions.

Consolidates compiler/OS differences that were previously scattered across
``emitter.py``, ``abi/mangle.py``, and ``abi/calling.py``
(architecture audit M-5).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import FrozenSet


# ── C++ reserved keywords ─────────────────────────────────────────
# Names that must be escaped with trailing ``_`` in generated C++.

CXX_KEYWORDS: FrozenSet[str] = frozenset({
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand",
    "bitor", "bool", "break", "case", "catch", "char", "class", "compl",
    "const", "constexpr", "const_cast", "continue", "decltype", "default",
    "delete", "do", "double", "dynamic_cast", "else", "enum", "explicit",
    "export", "extern", "false", "float", "for", "friend", "goto", "if",
    "inline", "int", "long", "mutable", "namespace", "new", "noexcept",
    "not", "not_eq", "nullptr", "operator", "or", "or_eq", "private",
    "protected", "public", "register", "reinterpret_cast", "return",
    "short", "signed", "sizeof", "static", "static_assert", "static_cast",
    "struct", "switch", "template", "this", "thread_local", "throw",
    "true", "try", "typedef", "typeid", "typename", "union", "unsigned",
    "using", "virtual", "void", "volatile", "wchar_t", "while", "xor",
    "xor_eq", "override", "final", "import", "module", "requires",
    "concept", "consteval", "constinit", "co_await", "co_return",
    "co_yield", "char8_t", "char16_t", "char32_t",
})


# ── C standard library global function names ─────────────────────
# Names declared at GLOBAL namespace scope by the C/POSIX library
# headers pulled in via runtime/common.h and runtime/intrinsics.h
# (<math.h>, <stdlib.h>, <cstdio>, <cstring>, <sys/times.h>).
# Generated code hoists Fortran locals to file scope as ``static``
# (-fno-automatic / SAVE), and e.g.
# ``static f2c_integer j1`` collides with ``double j1(double)``
# (first-kind Bessel, <math.h>).  Escape with a trailing ``_`` exactly
# like C++ keywords.  Names that are ALSO Fortran intrinsics
# (abs/log/sin/cos/...) are kept here as a second line of defense:
# DeclResolutionPass's intrinsic-collision rule escapes them for scoped
# symbols, but paths that only consult ``safe_ident`` (statement
# functions, ENTRY dummies, etc.) rely on this set.

CLIB_GLOBAL_FUNCTION_NAMES: FrozenSet[str] = frozenset({
    # <math.h> — C99/C11 math functions
    "acos", "acosh", "asin", "asinh", "atan", "atan2", "atanh",
    "cbrt", "ceil", "copysign", "cos", "cosh",
    "erf", "erfc", "exp", "exp10", "exp2", "expm1",
    "fabs", "fdim", "floor", "fma", "fmax", "fmin", "fmod", "frexp",
    "hypot", "ilogb",
    "j0", "j1", "jn",
    "ldexp", "lgamma", "llrint", "llround", "log", "log10", "log1p",
    "log2", "logb", "lrint", "lround",
    "modf", "nan", "nearbyint", "nextafter", "nexttoward",
    "pow", "remainder", "remquo", "rint", "round",
    "scalbln", "scalbn", "sin", "sinh", "sqrt",
    "tan", "tanh", "tgamma", "trunc",
    "y0", "y1", "yn",
    # glibc <math.h> extensions that are also declared globally
    "canonicalize", "drem", "finite", "gamma", "scalb", "significand",
    # <stdlib.h> — numeric / process helpers
    "abort", "abs", "atexit", "atof", "atoi", "atol", "atoll",
    "aligned_alloc",
    "bsearch", "calloc", "div", "exit", "free", "getenv",
    "labs", "ldiv", "llabs", "lldiv",
    "malloc", "mblen", "mbstowcs", "mbtowc", "qsort", "quick_exit",
    "rand", "realloc", "srand",
    "strtod", "strtof", "strtol", "strtoll", "strtoul", "strtoull",
    "strtold", "system",
    "wcstombs", "wctomb",
    # <ctime> — time helpers (runtime/fortran_string.h, intrinsics.h
    # pull these in; TIME/CLOCK are common F77 timing variable names)
    "asctime", "clock", "ctime", "difftime", "gmtime", "localtime",
    "mktime", "strftime", "time",
    # <sys/times.h> — process-times helper (runtime/intrinsics.h pulls
    # it in for the SECOND/DTIME intrinsics); TIMES is a common F77
    # timing counter variable name
    "times",
    # <cstdio> — stream I/O helpers
    "clearerr", "fclose", "feof", "ferror", "fflush", "fgetc", "fgetpos",
    "fgets", "fopen", "fprintf", "fputc", "fputs", "fread", "freopen",
    "fscanf", "fseek", "fsetpos", "ftell", "fwrite", "getc", "getchar",
    "gets", "perror", "printf", "putc", "putchar", "puts", "remove",
    "rename", "rewind", "scanf", "setbuf", "setvbuf", "snprintf",
    "sprintf", "sscanf", "tmpfile", "tmpnam", "ungetc", "vfprintf",
    "vfscanf", "vprintf", "vscanf", "vsnprintf", "vsprintf", "vsscanf",
    # <cstring> — string helpers
    "memchr", "memcmp", "memcpy", "memmove", "memset",
    "strcat", "strchr", "strcmp", "strcoll", "strcpy", "strcspn",
    "strdup", "strerror", "strlen", "strncat", "strncmp", "strncpy",
    "strpbrk", "strrchr", "strspn", "strstr", "strtok", "strxfrm",
})


@dataclass(frozen=True)
class AbiTarget:
    """Platform-specific ABI conventions for Fortran→C++ translation.

    Immutable — a single instance is created at pipeline startup and
    passed through ``PassContext``.
    """

    # ── Name mangling ──
    name_case: str = "lower"     # "lower" | "upper" | "preserve"
    name_suffix: str = "_"       # gfortran: "_",  ifort/win: ""

    # ── C++ reserved words ──
    keywords: FrozenSet[str] = field(default_factory=lambda: CXX_KEYWORDS)

    # ── Methods ──

    def mangle(self, name: str) -> str:
        """Apply ABI name mangling for a Fortran subroutine.

        gfortran convention: lowercase + ``_`` suffix.
        """
        n = name.lower() if self.name_case == "lower" else (
            name.upper() if self.name_case == "upper" else name)
        return n + self.name_suffix

    def safe_ident(self, name: str) -> str:
        """Escape a C++ identifier if it collides with a reserved keyword
        or a C standard library global function name.

        Memoized: called tens of millions of times during lowering with a
        small identifier vocabulary, so cache hits dominate.
        """
        if name in self.keywords or name in CLIB_GLOBAL_FUNCTION_NAMES:
            return name + "_"
        return name


# ── Default target (gfortran on Linux) ────────────────────────────

DEFAULT_TARGET = AbiTarget()
