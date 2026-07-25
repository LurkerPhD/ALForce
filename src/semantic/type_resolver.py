"""
Type resolver for Fortran AST.

.. deprecated:: 2026-07-25
    This module mutates ``parse.json`` in-place and duplicates logic now in:
    - ``src/passes/implicit_resolver.py`` (ImplicitResolverPass)
    - ``src/passes/decl_resolution.py`` (DeclResolutionPass)
    New code should use the HIR/Pass pipeline.  Kept only for legacy step4.

Walks the AST and annotates each expression node with its resolved C++ type.
Called by the semantic analyzer after symbol collection.
"""

from src.ast_nodes import (
    INTRINSIC_NAMES,
)
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType


class TypeResolver:
    """Resolves Fortran expression types and annotates AST nodes.

    Uses the global symbol table (from SemanticAnalyzer) and per-unit
    IMPLICIT rules to determine the type of every expression.
    """

    def __init__(self, global_symbols: dict, common_vars: set = None):
        # Build name-keyed lookup from serialized symbol arrays
        self.global_symbols: dict = {}
        for cat in ("subroutines", "functions", "variables"):
            for sym in global_symbols.get(cat, []):
                name = sym.get("name", "").lower()
                if name:
                    self.global_symbols[name] = sym
        self.common_vars: set = common_vars or set()
        self._implicit_rules: dict = {}  # first_letter -> Fortran type, per-unit

    def resolve_unit(self, unit: dict):
        """Resolve all expression types in a program unit."""
        self._implicit_rules = self._collect_implicit_rules(unit)
        body = unit.get("body", [])
        self._resolve_body(body)

    def _collect_implicit_rules(self, unit: dict) -> dict:
        """Extract IMPLICIT rules from unit body."""
        rules = {}
        for stmt in unit.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                ir = stmt.get("implicit_rules", {})
                if ir:
                    rules.update(ir)
        return rules

    def _resolve_body(self, body: list):
        """Recursively resolve expressions in a statement list."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            tt = stmt.get("__type__", "")
            if tt == "Assignment":
                self._resolve_node(stmt.get("target"))
                self._resolve_node(stmt.get("value"))
            elif tt == "Call":
                self._resolve_call_args(stmt)
            elif tt == "IfBlock":
                self._resolve_node(stmt.get("condition"))
                self._resolve_body(stmt.get("then_body", []))
                for eb in stmt.get("else_if_blocks", []):
                    self._resolve_node(eb.get("condition"))
                    self._resolve_body(eb.get("body", []))
                self._resolve_body(stmt.get("else_body", []))
            elif tt == "DoLoop":
                self._resolve_node(stmt.get("start"))
                self._resolve_node(stmt.get("end"))
                self._resolve_node(stmt.get("step"))
                self._resolve_body(stmt.get("body", []))
            elif tt == "IoStatement":
                self._resolve_node(stmt.get("format_expr"))
                self._resolve_body(stmt.get("io_list", []))
            elif tt == "SelectCase":
                self._resolve_node(stmt.get("select_expr"))
                for case in stmt.get("cases", []):
                    if isinstance(case, dict):
                        self._resolve_body(case.get("body", []))
            elif tt == "WhereConstruct":
                self._resolve_node(stmt.get("mask_expr"))
                self._resolve_body(stmt.get("body", []))
            elif tt == "ForallConstruct":
                self._resolve_body(stmt.get("body", []))
            elif tt == "ArithmeticIf":
                self._resolve_node(stmt.get("condition"))
            elif tt in ("ComputedGoto", "Goto", "Return", "Stop",
                        "DataStmt", "Allocate", "Deallocate", "NullifyStmt",
                        "Declaration", "Format", "PointerStmt",
                        "TypeDeclaration", "StructureDeclaration", "Equivalence"):
                pass  # No expression types to resolve
            elif tt == "PointerAssignment":
                self._resolve_node(stmt.get("target"))
                self._resolve_node(stmt.get("value"))
            elif tt in ("Subroutine", "Function"):
                # Contained subprogram: resolve its body
                self.resolve_unit(stmt)

    def _resolve_call_args(self, stmt: dict):
        """Resolve argument expression types for a Call statement."""
        for a in stmt.get("args", []):
            self._resolve_node(a)

    def _resolve_node(self, node):
        """Resolve the type of an expression node and annotate it."""
        if node is None:
            return ""
        if not isinstance(node, dict):
            return ""

        ntype = node.get("__type__", "")

        if ntype == "Identifier":
            return self._resolve_identifier(node)
        elif ntype == "Literal":
            return self._resolve_literal(node)
        elif ntype == "BinaryOp":
            lt = self._resolve_node(node.get("left"))
            rt = self._resolve_node(node.get("right"))
            return self._set_resolved(node, self._resolve_binary_type(lt, rt))
        elif ntype == "UnaryOp":
            ot = self._resolve_node(node.get("operand"))
            return self._set_resolved(node, ot or "f2c_integer")
        elif ntype == "ArrayRef":
            for idx in node.get("indices", []):
                self._resolve_node(idx)
            name = node.get("name", "").lower()
            return self._set_resolved(node, self._get_var_type(name))
        elif ntype == "FunctionCall":
            for a in node.get("args", []):
                self._resolve_node(a)
            return self._set_resolved(node, self._resolve_func_return(node))
        elif ntype == "SubstringRef":
            target = node.get("target", {})
            tt = self._resolve_node(target)
            return self._set_resolved(node, "f2c::fstring_view")
        elif ntype == "MemberAccess":
            return self._set_resolved(node, "f2c_integer")  # default
        elif ntype == "DataRepeatCount":
            return self._set_resolved(node, "f2c_integer")
        elif ntype == "ArrayConstructor":
            return self._set_resolved(node, "f2c_integer")
        return ""

    def _set_resolved(self, node: dict, resolved_type: str) -> str:
        """Annotate node with resolved type and return it."""
        node["resolved_type"] = resolved_type
        return resolved_type

    def _resolve_identifier(self, node: dict) -> str:
        """Resolve type of an Identifier by looking up the symbol table."""
        name = node.get("name", "").lower()
        resolved = self._get_var_type(name)
        self._set_resolved(node, resolved)
        return resolved

    def _resolve_literal(self, node: dict) -> str:
        """Resolve type of a Literal from its lit_type."""
        lt = node.get("lit_type", "INTEGER")
        if lt == "INTEGER":
            resolved = "f2c_integer"
        elif lt in ("REAL", "DOUBLE"):
            resolved = "f2c_real"
        elif lt == "COMPLEX":
            resolved = "f2c_complex"
        elif lt == "LOGICAL":
            resolved = "f2c_logical"
        elif lt == "CHARACTER":
            raw = node.get("value", "")
            clen = len(str(raw)) - 2 if str(raw).startswith("'") else 1
            if clen < 1:
                clen = 1
            resolved = f"f2c::fstring<{clen}>"
        elif lt == "HOLLERITH":
            resolved = "f2c_integer"
        elif lt == "LOGICAL":
            resolved = "f2c_logical"
        else:
            resolved = "f2c_integer"
        self._set_resolved(node, resolved)
        return resolved

    def _resolve_binary_type(self, left_type: str, right_type: str) -> str:
        """Determine the result type of a binary operation."""
        if "real" in left_type.lower() or "real" in right_type.lower() \
           or "double" in left_type.lower() or "double" in right_type.lower():
            return "f2c_real"
        return "f2c_integer"

    def _resolve_func_return(self, node: dict) -> str:
        """Determine the return type of a function call."""
        name = node.get("name", "").lower()
        # Check intrinsic status
        if node.get("is_intrinsic", False) and name.upper() not in ("TRIM", "LEN_TRIM"):
            # Most intrinsics return integer; real-returning ones handled by codegen
            return "f2c_integer"
        # Check symbol table for known functions
        if name in self.global_symbols:
            sym = self.global_symbols[name]
            if sym.get("sym_type") == "FUNCTION":
                ft = sym.get("data_type", "")
                if ft:
                    return self._fort_type_to_c(ft)
        # Fall back to implicit typing
        first = name[0] if name else 'i'
        return "f2c_integer" if first in 'ijklmn' else "f2c_real"

    def _get_var_type(self, name: str) -> str:
        """Look up a variable's C++ type from the symbol table and implicit rules."""
        name_low = name.lower()
        if name_low in self.global_symbols:
            sym = self.global_symbols[name_low]
            ft = sym.get("data_type", "")
            if ft:
                return self._fort_type_to_c(ft)
            # Check if it's an array
            if sym.get("is_array"):
                return "f2c_integer"  # element type default
        # Implicit typing
        first = name_low[0] if name_low else 'i'
        if first in self._implicit_rules:
            return self._fort_type_to_c(self._implicit_rules[first])
        return "f2c_integer" if first in 'ijklmn' else "f2c_real"

    @staticmethod
    def _fort_type_to_c(fort_type: str) -> str:
        """Convert Fortran type name to C++ type string.

        Delegates to the unified mapping in ``src/type_mapping.py``.
        """
        ft = FortranType.from_decl(fort_type, kind=0, length=0)
        cpp = fortran_to_cpp_type(ft, flags=TypeMappingFlags())
        return cpp.name if hasattr(cpp, 'name') else "f2c_integer"
