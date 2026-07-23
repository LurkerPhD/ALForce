"""
Unified symbol table for the deepf2c transformer.

Single source of truth for variable types, function signatures,
COMMON block membership, SAVE status, and implicit typing.

Initialized from ``analyze.json`` and augmented per-file during
transformation.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.type_mapping import fortran_type_str_to_cpp, TypeMappingFlags


@dataclass
class VarSymbol:
    """A variable or function symbol."""
    name: str                     # lowercased
    cpp_type: Optional[CppType] = None
    cpp_name: str = ""            # C++ function name (for intrinsics)
    fortran_type: str = ""        # original Fortran type string
    is_array: bool = False
    dimensions: list = field(default_factory=list)
    is_common: bool = False       # member of COMMON block
    common_name: str = ""
    is_save: bool = False
    is_parameter: bool = False
    is_external: bool = False
    is_intrinsic: bool = False
    sym_type: str = "VARIABLE"    # VARIABLE, SUBROUTINE, INTRINSIC, FUNCTION
    return_type: str = ""         # for FUNCTIONS
    file_id: str = ""
    char_len: int = 0


class SymbolTable:
    """Unified symbol table for Fortran → C++ translation.

    Provides:
    - ``lookup(name)``      → VarSymbol or None
    - ``resolve_type(name)`` → CppType (with implicit typing fallback)
    - ``declare(name, ...)`` → register a new symbol
    - ``is_function(name)`` → bool
    """

    def __init__(self, analyze_result: dict = None,
                 type_flags: TypeMappingFlags = None):
        self._symbols: Dict[str, VarSymbol] = {}
        self._type_flags = type_flags or TypeMappingFlags()
        self._implicit_rules: Dict[str, str] = {}

        # Always load intrinsics (language built-ins)
        self._load_intrinsics()

        if analyze_result:
            self._load_from_analyze(analyze_result)

    # ── Loading ───────────────────────────────────────────────────

    def _load_intrinsics(self):
        """Pre-populate all Fortran intrinsics."""
        from src.ast_nodes import FORTRAN_INTRINSIC_TO_C, INTRINSIC_NAMES
        for name in INTRINSIC_NAMES:
            low = name.lower()
            c_name = FORTRAN_INTRINSIC_TO_C.get(name, f"f2c::{low}")
            ret = "INTEGER"
            if "real" in c_name or "float" in c_name or c_name in (
                "std::sin", "std::cos", "std::tan", "std::sqrt",
                "std::log", "std::log10", "std::exp",
                "std::fabs", "std::acos", "std::asin", "std::atan", "std::atan2"):
                ret = "REAL"
            if "double" in c_name or "_double" in c_name:
                ret = "DOUBLE PRECISION"
            self._symbols[low] = VarSymbol(
                name=low, sym_type="INTRINSIC",
                cpp_name=c_name,
                return_type=ret,
                cpp_type=CppFundamentalType(
                    name=fortran_type_str_to_cpp(ret, flags=self._type_flags),
                    size=4,
                ) if ret else None,
            )

    def _load_from_analyze(self, analyze_result: dict):
        """Load symbols from the semantic analyzer output.
        Always pre-loads intrinsics first."""
        self._load_intrinsics()
        gs = analyze_result.get("global_symbols", {})
        for sym in gs.get("subroutines", []):
            name = sym.get("name", "").lower()
            if name:
                self._symbols[name] = VarSymbol(
                    name=name, sym_type="SUBROUTINE",
                    file_id=sym.get("file_id", ""),
                )

        for sym in gs.get("functions", []):
            name = sym.get("name", "").lower()
            if name:
                rt = sym.get("data_type", "")
                self._symbols[name] = VarSymbol(
                    name=name, sym_type="FUNCTION",
                    return_type=rt,
                    cpp_type=self._fort_str_to_cpp(rt) if rt else None,
                    file_id=sym.get("file_id", ""),
                )

        for sym in gs.get("variables", []):
            name = sym.get("name", "").lower()
            if not name:
                continue
            ft = sym.get("data_type", "")
            is_save = ft == "SAVE"
            cn = sym.get("common_name", "")
            self._symbols[name] = VarSymbol(
                name=name, sym_type="VARIABLE",
                fortran_type=ft if not is_save else "",
                is_array=sym.get("is_array", False),
                is_save=is_save,
                is_common=bool(cn),
                common_name=cn,
                cpp_type=self._fort_str_to_cpp(ft) if ft and not is_save else None,
                file_id=sym.get("file_id", ""),
            )

    def _fort_str_to_cpp(self, fort_type: str) -> Optional[CppType]:
        """Map a Fortran type string to CppType."""
        cpp_name = fortran_type_str_to_cpp(fort_type, flags=self._type_flags)
        return CppFundamentalType(name=cpp_name, size=4)

    # ── Declaration ───────────────────────────────────────────────

    def declare(self, name: str, cpp_type: Optional[CppType] = None,
                fortran_type: str = "", is_array: bool = False,
                dimensions: list = None, is_save: bool = False,
                is_parameter: bool = False, char_len: int = 0,
                is_common: bool = False, common_name: str = ""):
        """Declare a variable (overwrites if exists, to refine type)."""
        low = name.lower()
        existing = self._symbols.get(low)
        if existing and existing.sym_type != "VARIABLE":
            return  # don't overwrite subroutines/functions
        self._symbols[low] = VarSymbol(
            name=low,
            cpp_type=cpp_type,
            fortran_type=fortran_type,
            is_array=is_array,
            dimensions=dimensions or [],
            is_save=is_save,
            is_parameter=is_parameter,
            char_len=char_len,
            is_common=is_common,
            common_name=common_name,
            sym_type="VARIABLE",
        )

    def declare_function(self, name: str, sym_type: str = "SUBROUTINE",
                          return_type: str = "", file_id: str = ""):
        """Declare a subroutine/function."""
        low = name.lower()
        self._symbols[low] = VarSymbol(
            name=low, sym_type=sym_type,
            return_type=return_type,
            file_id=file_id,
            cpp_type=self._fort_str_to_cpp(return_type) if return_type else None,
        )

    # ── Implicit typing ───────────────────────────────────────────

    def declare_implicit(self, name: str) -> VarSymbol:
        """Declare a variable using Fortran implicit typing rules.
        I-N → INTEGER, A-H and O-Z → REAL."""
        low = name.lower()
        if low in self._symbols:
            return self._symbols[low]

        first = low[0] if low else 'i'
        is_int = first in 'ijklmn'
        cpp_name = "f2c_integer" if is_int else "f2c_real"
        cpp_type = CppFundamentalType(name=cpp_name, size=4)
        ft = "INTEGER" if is_int else "REAL"

        self._symbols[low] = VarSymbol(
            name=low, cpp_type=cpp_type, fortran_type=ft,
        )
        return self._symbols[low]

    def ensure_implicit_decls(self, names: Set[str]):
        """Declare all names that aren't already known via implicit typing.
        Skips known symbols (intrinsics, functions, subroutines)."""
        for name in names:
            low = name.lower()
            if low in self._symbols:
                # Already known — skip (could be intrinsic/func/var)
                continue
            self.declare_implicit(name)

    # ── Lookup ────────────────────────────────────────────────────

    def lookup(self, name: str) -> Optional[VarSymbol]:
        """Look up a symbol by name."""
        return self._symbols.get(name.lower())

    def resolve_type(self, name: str) -> Optional[CppType]:
        """Resolve a variable's C++ type, with implicit typing fallback."""
        low = name.lower()
        sym = self._symbols.get(low)
        if sym is not None and sym.cpp_type is not None:
            return sym.cpp_type
        # Implicit typing fallback
        sym = self.declare_implicit(name)
        return sym.cpp_type

    def is_function(self, name: str) -> bool:
        """Check if a name is a known subroutine or function."""
        low = name.lower()
        sym = self._symbols.get(low)
        return sym is not None and sym.sym_type in ("SUBROUTINE", "FUNCTION")

    def is_intrinsic(self, name: str) -> bool:
        """Check if a name is an intrinsic (in symbol table with INTRINSIC type)."""
        low = name.lower()
        sym = self._symbols.get(low)
        if sym is None:
            return False
        return sym.sym_type == "INTRINSIC"

    def is_save(self, name: str) -> bool:
        """Check if a variable has the SAVE attribute."""
        low = name.lower()
        sym = self._symbols.get(low)
        return sym is not None and sym.is_save

    def is_common_member(self, name: str) -> bool:
        """Check if a variable is a member of a COMMON block."""
        low = name.lower()
        sym = self._symbols.get(low)
        return sym is not None and sym.is_common

    def get_file_id(self, name: str) -> str:
        """Get the file_id where a symbol is defined."""
        low = name.lower()
        sym = self._symbols.get(low)
        return sym.file_id if sym else ""

    def get_cpp_type(self, name: str) -> Optional[CppType]:
        """Get the C++ type for a name, or None."""
        return self.resolve_type(name)

    def __contains__(self, name: str) -> bool:
        return name.lower() in self._symbols

    def __getitem__(self, name: str) -> VarSymbol:
        return self._symbols[name.lower()]

    def items(self):
        return self._symbols.items()
