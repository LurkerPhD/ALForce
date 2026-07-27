"""
Implicit type resolution pass.

Fortran's implicit typing rules (I-N → INTEGER, A-H/O-Z → REAL, ...)
are applied here.  This pass walks all program units, collects
IMPLICIT statements, identifies undeclared variables, and assigns
explicit C++ types.

After this pass, ``ctx.implicit_types`` contains a
``{unit_name: {var_name: CppType}}`` map that the transformer
can consult instead of doing ad-hoc implicit resolution.
"""

from __future__ import annotations
from typing import Dict, List, Any, Optional

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppStringType,
)
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType
from src.abi.mangle import safe_ident


# ═══════════════════════════════════════════════════════════════════
# Default Fortran implicit rules (F77)
# ═══════════════════════════════════════════════════════════════════

_DEFAULT_IMPLICIT: Dict[str, str] = {}
for _c in range(ord('a'), ord('z') + 1):
    _letter = chr(_c)
    if _letter in 'ijklmn':
        _DEFAULT_IMPLICIT[_letter] = "INTEGER"
    else:
        _DEFAULT_IMPLICIT[_letter] = "REAL"


class ImplicitResolverPass(Pass):
    """Resolve implicit types for all Fortran variables.

    Input:  parse_result dict (from parse.json)
    Output: same parse_result dict (side effect: ctx.implicit_types populated)

    After this pass, every variable in every unit either:
    - Has an explicit type from a declaration, OR
    - Has an implicit type derived from IMPLICIT rules

    Results are stored in ``ctx.implicit_types`` as:
        {(source_file, unit_name): {var_name_lower: CppType}}
    """

    name = "implicit-resolver"
    description = "Apply Fortran implicit typing rules (I-N→INTEGER, etc.)"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units", "parse_result"}
    produces: Set[str] = {"implicit_types"}

    def __init__(self):
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        flags = TypeMappingFlags(
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            name_suffix=ctx.name_suffix,
        )

        # Storage: {(file_id, unit_name): {var_name_lower: CppType}}
        implicit_types: Dict[tuple, Dict[str, CppType]] = {}
        # Storage for IMPLICIT rules per unit (for later passes)
        unit_rules: Dict[tuple, Dict[str, str]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            source_path = finfo.get("source_path", "")
            units = finfo.get("units", [])
            for unit in units:
                self._resolve_unit(unit, file_id, source_path,
                                   implicit_types, unit_rules, flags)

        # Store in context
        ctx.implicit_types = implicit_types
        ctx.unit_implicit_rules = unit_rules

        # ── Write implicit types into ctx.global_symbols (HirSymbol.cpp_type) ──
        from src.hir.nodes import HirSymbol
        gs = ctx.global_symbols
        for (file_id, uname), var_types in implicit_types.items():
            for vname, cpp_type in var_types.items():
                sym = gs.get(vname)
                if sym is None:
                    # Create a new HirSymbol for implicitly-typed variables
                    # that were not collected by SymbolCollectorPass
                    sym = HirSymbol(
                        name=vname, cpp_name=safe_ident(vname),
                        cpp_type=cpp_type,
                    )
                    gs[vname] = sym
                elif sym.cpp_type is None:
                    sym.cpp_type = cpp_type  # fill in type for lowering

        # ── Resolve function return types using IMPLICIT rules ──
        # FUNCTION units without explicit return_type get their type from
        # the function name's first letter and the unit's IMPLICIT rules.
        # Re-derive rules from the dict AST to handle custom IMPLICIT statements.
        hir_units = ctx.hir_units
        _rules_cache: Dict[str, Dict[str, str]] = {}

        def _get_rules_for_unit(unit_name: str) -> Dict[str, str]:
            """Get IMPLICIT rules for a unit (defaults + custom)."""
            if unit_name not in _rules_cache:
                rules = dict(_DEFAULT_IMPLICIT)
                for finfo in files:
                    for unit in finfo.get("units", []):
                        if unit.get("name", "").lower() == unit_name.lower():
                            for stmt in unit.get("body", []):
                                if not isinstance(stmt, dict):
                                    continue
                                if stmt.get("__type__") == "Declaration":
                                    vt = stmt.get("var_type", "")
                                    ir = stmt.get("implicit_rules")
                                    # Only IMPLICIT statements carry meaningful implicit_rules
                                    if ir is not None and vt == "IMPLICIT":
                                        if isinstance(ir, (list, dict)) and len(ir) == 0:
                                            rules = {}  # IMPLICIT NONE
                                        elif isinstance(ir, dict) and ir:
                                            rules.update(ir)
                            break
                _rules_cache[unit_name] = rules
            return _rules_cache[unit_name]

        for hu in hir_units:
            if hu.kind.name != 'FUNCTION' or hu.return_type is not None or not hu.name:
                continue
            rules = _get_rules_for_unit(hu.name)
            first = hu.name[0].lower()
            ft = rules.get(first, "REAL")  # IMPLICIT NONE → empty dict → REAL is wrong but that's Fortran
            if ft == "INTEGER":
                hu.return_type = CppFundamentalType("f2c_integer", 4)
            elif ft == "REAL":
                hu.return_type = CppFundamentalType("f2c_real", 4)
            elif ft == "COMPLEX":
                hu.return_type = CppFundamentalType("f2c_complex", flags.real_width * 2)
            elif ft in ("DOUBLE PRECISION", "DOUBLE"):
                hu.return_type = CppFundamentalType("f2c_double", 8)
            elif ft == "LOGICAL":
                hu.return_type = CppFundamentalType("f2c_logical", 4)
            elif ft.startswith("CHARACTER"):
                hu.return_type = CppStringType(length=1)
            else:
                hu.return_type = CppFundamentalType("f2c_real", 4)

        return PassResult.success(input_data)

    # ── Unit-level resolution ─────────────────────────────────

    def _resolve_unit(self, unit: dict, file_id: str, source_path: str,
                       result: Dict[tuple, Dict[str, CppType]],
                       unit_rules: Dict[tuple, Dict[str, str]],
                       flags: TypeMappingFlags):
        """Resolve implicit types for a single program unit."""
        utype = unit.get("__type__", "")
        uname = unit.get("name", "implied")

        # Step 1: Collect IMPLICIT rules
        rules = dict(_DEFAULT_IMPLICIT)  # start with defaults
        is_implicit_none = False
        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                ir = stmt.get("implicit_rules")
                # Only IMPLICIT statements carry implicit_rules; other declarations
                # (REAL, INTEGER, etc.) default to {} from the dataclass field.
                if ir is not None and vt == "IMPLICIT":
                    # IMPLICIT NONE → parser may produce {} (empty dict) or [] (empty list)
                    # Missing ir → no IMPLICIT statement → use defaults
                    if isinstance(ir, (list, dict)) and len(ir) == 0:
                        is_implicit_none = True
                        rules = {}
                    elif isinstance(ir, dict) and ir:
                        rules.update(ir)

        # Store IMPLICIT rules for this unit
        unit_rules[(file_id, uname)] = dict(rules)

        if is_implicit_none:
            # No implicit typing — everything must be declared
            result[(file_id, uname)] = {}
            for child in unit.get("contains", []):
                self._resolve_unit(child, file_id, source_path, result, unit_rules, flags)
            return

        # Step 2: Collect explicitly declared variable names
        declared: set = set()
        params = unit.get("params", [])
        for p in params:
            pname = p.get("name", "") if isinstance(p, dict) else str(p)
            if pname and pname != "*":
                declared.add(pname.lower())

        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            tt = stmt.get("__type__", "")
            if tt == "Declaration":
                vt = stmt.get("var_type", "")
                if vt in ("PARAMETER", "IMPLICIT", "EXTERNAL", ""):
                    pass  # PARAMETER names may overlap, but they're still declared
                if vt in ("COMMON",):
                    for vi in stmt.get("variables", []):
                        vn = vi.get("name", "").lower()
                        if vn:
                            declared.add(vn)
                elif vt not in ("PARAMETER", "IMPLICIT", ""):
                    for vi in stmt.get("variables", []):
                        vn = vi.get("name", "").lower()
                        if vn:
                            declared.add(vn)

        # Step 3: Collect all variable references in the body
        all_refs: set = set()
        self._collect_var_refs(body, all_refs)

        # Step 4: Compute implicit types for undeclared variables
        unit_types: Dict[str, CppType] = {}
        for vname in sorted(all_refs):
            if vname in declared:
                continue
            first_letter = vname[0] if vname else 'i'
            fort_type = rules.get(first_letter, "REAL")
            cpp_type = self._fort_str_to_cpp(fort_type, flags)
            unit_types[vname] = cpp_type
            self._dc.warning(
                "W001",
                f"Implicitly typed variable '{vname}' as {fort_type}",
                SourceLocation(file=source_path),
            )

        result[(file_id, uname)] = unit_types

        # Recurse into CONTAINS
        for child in unit.get("contains", []):
            self._resolve_unit(child, file_id, source_path, result, unit_rules, flags)

    # ── Variable reference collection ─────────────────────────

    @staticmethod
    def _collect_var_refs(body: list, result: set):
        """Recursively collect all variable name references from a body."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            tt = stmt.get("__type__", "")

            # Direct name references
            name = stmt.get("name", "")
            if name and tt not in ("Call", "FunctionCall", "Declaration", "Format",
                                    "TypeDeclaration", "StructureDeclaration",
                                    "UseStmt", "Interface"):
                if isinstance(name, str) and not name.isdigit():
                    result.add(name.lower())

            # Assignment target
            if tt == "Assignment":
                target = stmt.get("target")
                if isinstance(target, dict):
                    tname = target.get("name", "")
                    if tname:
                        result.add(tname.lower())

            # DO loop variable
            if tt == "DoLoop":
                dv = stmt.get("var_name", "")
                if dv:
                    result.add(dv.lower())

            # I/O list items
            if tt == "IoStatement":
                for item in stmt.get("io_list", []):
                    if isinstance(item, dict):
                        iname = item.get("name", "")
                        if iname:
                            result.add(iname.lower())
                    elif isinstance(item, str) and item:
                        result.add(item.lower())

            # DATA targets
            if tt == "DataStmt":
                for target in stmt.get("targets", []):
                    if isinstance(target, dict):
                        tname = target.get("name", "")
                        if tname:
                            result.add(tname.lower())

            # Recurse into all dict/list children
            for key, val in stmt.items():
                if key in ("__type__", "node_type", "resolved_type", "var_type"):
                    continue
                if isinstance(val, dict):
                    ImplicitResolverPass._collect_var_refs([val], result)
                elif isinstance(val, list):
                    ImplicitResolverPass._collect_var_refs(val, result)

    # ── Type helpers ──────────────────────────────────────────

    @staticmethod
    def _fort_str_to_cpp(fort_type: str, flags: TypeMappingFlags) -> CppType:
        """Map a Fortran type string to CppType."""
        if fort_type == "INTEGER":
            return CppFundamentalType("f2c_integer", flags.int_width)
        if fort_type == "REAL":
            return CppFundamentalType("f2c_real", flags.real_width)
        if fort_type in ("DOUBLE PRECISION", "DOUBLE"):
            return CppFundamentalType("f2c_double", 8)
        if fort_type == "COMPLEX":
            return CppFundamentalType("f2c_complex", flags.real_width * 2)
        if fort_type == "LOGICAL":
            return CppFundamentalType("f2c_logical", flags.int_width)
        if fort_type == "CHARACTER":
            return CppFundamentalType("char", 1)
        # Try the full type mapper
        ft = FortranType.from_decl(fort_type, kind=0, length=0)
        return fortran_to_cpp_type(ft, flags)
