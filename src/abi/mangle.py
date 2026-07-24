"""
ABI name mangling for Fortran → C++ translation.

Centralizes all naming conventions: C++ keyword escaping, function name
suffixes (gfortran '_', ifort none), and compiler-specific macros.
"""

CXX_KEYWORDS = {
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor",
    "bool", "break", "case", "catch", "char", "class", "compl", "const",
    "constexpr", "const_cast", "continue", "decltype", "default", "delete",
    "do", "double", "dynamic_cast", "else", "enum", "explicit", "export",
    "extern", "false", "float", "for", "friend", "fun", "goto", "if", "inline",
    "int", "long", "mutable", "namespace", "new", "noexcept", "not",
    "not_eq", "nullptr", "operator", "or", "or_eq", "override", "private",
    "protected", "public", "register", "reinterpret_cast", "return",
    "short", "signed", "sizeof", "static", "static_assert", "static_cast",
    "struct", "switch", "template", "this", "throw", "true", "try",
    "typedef", "typeid", "typename", "union", "unsigned", "using",
    "virtual", "void", "volatile", "wchar_t", "while", "xor", "xor_eq",
    "errno",
}


def safe_ident(name: str) -> str:
    """Escape a Fortran identifier if it conflicts with a C++ keyword."""
    if name in CXX_KEYWORDS:
        return name + "_"
    return name


def compiler_header_macros(compiler: str) -> list:
    """Return #define lines for compiler-specific macros."""
    if compiler == "ifort":
        return ['#define F2C_COMPILER_IFORT', '#define F2C_ABI_IFORT']
    return ['#define F2C_COMPILER_GFORTRAN', '#define F2C_ABI_GFORTRAN']
