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
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType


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
    is_pointer: bool = False
    is_parameter: bool = False
    is_external: bool = False
    is_intrinsic: bool = False
    sym_type: str = "VARIABLE"    # VARIABLE, SUBROUTINE, INTRINSIC, FUNCTION
    return_type: str = ""         # for FUNCTIONS
    file_id: str = ""
    char_len: int = 0


class SymbolTable:
    """Unified symbol table for Fortran → C++ translation.

    Supports scope-based isolation: each program unit (subroutine/function/
    program) gets its own scope.  ``lookup()`` searches innermost first.

    Two-phase usage::

        # Phase 1 — scan all units
        for unit in units:
            symtab.enter_scope(unit)
            symtab.declare_params(unit)
            ...
            symtab.exit_scope()

        # Phase 2 — transform using symtab (read-only)
        for unit in units:
            symtab.enter_scope(unit)
            # emit statements
            symtab.exit_scope()
    """

    def __init__(self, analyze_result: dict = None,
                 type_flags: TypeMappingFlags = None):
        self._scopes: List[Dict[str, VarSymbol]] = [{}]  # stack; index 0 = global
        self._type_flags = type_flags or TypeMappingFlags()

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
            self._scopes[0][low] = VarSymbol(
                name=low, sym_type="INTRINSIC",
                cpp_name=c_name,
                return_type=ret,
                cpp_type=fortran_to_cpp_type(
                    FortranType.from_decl(ret, kind=0, length=0),
                    flags=self._type_flags,
                ) if ret else None,
            )

    def _load_from_analyze(self, analyze_result: dict):
        """Load symbols from the semantic analyzer output into global scope."""
        self._load_intrinsics()
        gs = analyze_result.get("global_symbols", {})
        for sym in gs.get("subroutines", []):
            name = sym.get("name", "").lower()
            if name:
                self._scopes[0][name] = VarSymbol(
                    name=name, sym_type="SUBROUTINE",
                    file_id=sym.get("file_id", ""),
                )

        for sym in gs.get("functions", []):
            name = sym.get("name", "").lower()
            if name:
                rt = sym.get("type", "")
                self._scopes[0][name] = VarSymbol(
                    name=name, sym_type="FUNCTION",
                    return_type=rt,
                    cpp_type=self._fort_str_to_cpp(rt) if rt else None,
                    file_id=sym.get("file_id", ""),
                )

        for sym in gs.get("variables", []):
            name = sym.get("name", "").lower()
            if not name:
                continue
            ft = sym.get("type", "")
            is_save = ft == "SAVE"
            cn = sym.get("common_name", "")
            self._scopes[0][name] = VarSymbol(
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
        ft = FortranType.from_decl(fort_type, kind=0, length=0)
        return fortran_to_cpp_type(ft, flags=self._type_flags)

    # ── Declaration ───────────────────────────────────────────────

    def declare(self, name: str, cpp_type: Optional[CppType] = None,
                fortran_type: str = "", is_array: bool = False,
                dimensions: list = None, is_save: bool = False,
                is_parameter: bool = False, char_len: int = 0,
                is_common: bool = False, common_name: str = "",
                is_pointer: bool = False, cpp_name: str = ""):
        """Declare a variable in the current scope.
        For parameters with no explicit type, applies implicit typing."""
        low = name.lower()
        existing = self.lookup(low)
        if existing and existing.sym_type != "VARIABLE":
            return
        # Preserve parameter flag if already set — prevents body-level
        # declarations from overwriting subroutine/function parameter status.
        if existing and existing.is_parameter:
            is_parameter = True
        if cpp_type is None and is_parameter:
            first = low[0] if low else 'i'
            is_int = first in 'ijklmn'
            type_name = "f2c_integer" if is_int else "f2c_real"
            cpp_type = CppFundamentalType(name=type_name, size=4)
        self._current[low] = VarSymbol(
            name=low,
            cpp_type=cpp_type,
            cpp_name=cpp_name,
            fortran_type=fortran_type,
            is_array=is_array,
            dimensions=dimensions or [],
            is_save=is_save,
            is_parameter=is_parameter,
            is_pointer=is_pointer,
            char_len=char_len,
            is_common=is_common,
            common_name=common_name,
            sym_type="VARIABLE",
        )

    def declare_function(self, name: str, sym_type: str = "SUBROUTINE",
                          return_type: str = "", file_id: str = ""):
        """Declare a subroutine/function in global scope."""
        low = name.lower()
        self._scopes[0][low] = VarSymbol(
            name=low, sym_type=sym_type,
            return_type=return_type,
            file_id=file_id,
            cpp_type=self._fort_str_to_cpp(return_type) if return_type else None,
        )

    def declare_implicit(self, name: str) -> VarSymbol:
        """Declare a variable using Fortran implicit typing rules.
        I-N → INTEGER, A-H and O-Z → REAL.
        Updates existing entries if they lack a C++ type."""
        low = name.lower()
        # Check only the current scope first
        existing = self.lookup_current(low)
        if existing is not None:
            if existing.cpp_type is not None:
                return existing
            # Has cpp_type=None — fall through to apply implicit typing

        # Check parent scopes
        existing_any = self.lookup(low)
        if existing_any is not None and existing_any.cpp_type is not None and not existing_any.is_parameter:
            # Non-parameter in outer scope — can use that definition
            return existing_any

        first = low[0] if low else 'i'
        is_int = first in 'ijklmn'
        cpp_name = "f2c_integer" if is_int else "f2c_real"
        cpp_type = CppFundamentalType(name=cpp_name, size=4)
        ft = "INTEGER" if is_int else "REAL"

        # If the existing entry is in current scope, update it in-place
        existing_curr = self.lookup_current(low)
        if existing_curr is not None:
            existing_curr.cpp_type = cpp_type
            existing_curr.fortran_type = ft
            return existing_curr

        self._current[low] = VarSymbol(
            name=low, cpp_type=cpp_type, fortran_type=ft,
        )
        return self._current[low]

    def ensure_implicit_decls(self, names: Set[str]):
        """Apply implicit typing to all variable names that lack a C++ type.
        Skips intrinsics, functions, and subroutines."""
        for name in names:
            low = name.lower()
            existing = self._symbols.get(low)
            if existing:
                if existing.sym_type != "VARIABLE":
                    continue  # intrinsic, function, subroutine
                if existing.cpp_type is not None:
                    continue  # already typed
            self.declare_implicit(name)

    # ── Scopes ────────────────────────────────────────────────────

    def enter_scope(self, scope_name: str = ""):
        """Push a new scope (e.g., for a subroutine/function/program)."""
        self._scopes.append({})

    def exit_scope(self):
        """Pop the current scope. Returns the popped scope dict."""
        return self._scopes.pop()

    @property
    def _current(self) -> Dict[str, VarSymbol]:
        """The innermost (current) scope."""
        return self._scopes[-1]

    @property
    def _symbols(self) -> Dict[str, VarSymbol]:
        """Merged view of all scopes (for iteration)."""
        result = {}
        for scope in self._scopes:
            result.update(scope)
        return result

    # ── Lookup ────────────────────────────────────────────────────

    def lookup(self, name: str) -> Optional[VarSymbol]:
        """Look up a symbol by name, searching innermost scope first."""
        low = name.lower()
        for scope in reversed(self._scopes):
            if low in scope:
                return scope[low]
        return None

    def lookup_current(self, name: str) -> Optional[VarSymbol]:
        """Look up a symbol only in the current (innermost) scope."""
        low = name.lower()
        if low in self._current:
            return self._current[low]
        return None

    def resolve_type(self, name: str) -> Optional[CppType]:
        """Resolve a variable's C++ type, with implicit typing fallback."""
        sym = self.lookup(name)
        if sym is not None and sym.cpp_type is not None:
            return sym.cpp_type
        sym = self.declare_implicit(name)
        return sym.cpp_type

    def is_function(self, name: str) -> bool:
        """Check if a name is a known subroutine or function."""
        sym = self.lookup(name)
        return sym is not None and sym.sym_type in ("SUBROUTINE", "FUNCTION")

    def is_intrinsic(self, name: str) -> bool:
        """Check if a name is an intrinsic (in symbol table with INTRINSIC type)."""
        sym = self.lookup(name)
        return sym is not None and sym.sym_type == "INTRINSIC"

    def is_save(self, name: str) -> bool:
        """Check if a variable has the SAVE attribute."""
        sym = self.lookup(name)
        return sym is not None and sym.is_save

    def is_common_member(self, name: str) -> bool:
        """Check if a variable is a member of a COMMON block."""
        sym = self.lookup(name)
        return sym is not None and sym.is_common

    def get_file_id(self, name: str) -> str:
        """Get the file_id where a symbol is defined."""
        sym = self.lookup(name)
        return sym.file_id if sym else ""

    def get_cpp_type(self, name: str) -> Optional[CppType]:
        """Get the C++ type for a name, or None."""
        return self.resolve_type(name)

    def __contains__(self, name: str) -> bool:
        return self.lookup(name) is not None

    def __getitem__(self, name: str) -> VarSymbol:
        sym = self.lookup(name)
        if sym is None:
            raise KeyError(name)
        return sym

    def items(self):
        return self._symbols.items()
