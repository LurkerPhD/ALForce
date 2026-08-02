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


@dataclass(frozen=True)
class AbiTarget:
    """Platform-specific ABI conventions for Fortran→C++ translation.

    Immutable — a single instance is created at pipeline startup and
    passed through ``PassContext``.
    """

    # ── Name mangling ──
    name_case: str = "lower"     # "lower" | "upper" | "preserve"
    name_suffix: str = "_"       # gfortran: "_",  ifort/win: ""

    # ── Program entry point ──
    program_return_type: str = "int"
    program_signature: str = "int argc, char** argv"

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
        """Escape a C++ identifier if it collides with a reserved keyword.

        Memoized: called tens of millions of times during lowering with a
        small identifier vocabulary, so cache hits dominate.
        """
        if name in self.keywords:
            return name + "_"
        return name

    def is_keyword(self, name: str) -> bool:
        """Check if *name* is a C++ reserved keyword."""
        return name in self.keywords


# ── Default target (gfortran on Linux) ────────────────────────────

DEFAULT_TARGET = AbiTarget()
