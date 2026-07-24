"""
Semantic analyzer for Fortran AST.

Performs cross-file analysis:
- Symbol table construction
- Type deduction
- COMMON block merging
- EQUIVALENCE alias analysis
- Call graph construction
"""

from typing import List, Dict, Optional
from src.ast_nodes import (
    Program, Subroutine, Function, BlockData,
    Declaration, SymbolInfo, CommonBlockInfo, ASTNode, NodeType,
    VariableInfo, Identifier, Assignment, Call, INTRINSIC_NAMES
)


class SemanticAnalyzer:
    """Cross-file semantic analysis for Fortran code."""

    def __init__(self, diagnostics: 'DiagnosticCollector' = None):
        self.symbols: Dict[str, SymbolInfo] = {}  # global symbol table
        self.common_blocks: Dict[str, CommonBlockInfo] = {}
        self.call_graph: list = []
        self.warnings: list = []
        # Diagnostic collector (shared across pipeline)
        if diagnostics is None:
            from src.diagnostics import DiagnosticCollector
            diagnostics = DiagnosticCollector()
        self.diagnostics = diagnostics

    def _warn(self, code: str, message: str, file_id: str = "", line: int = 0):
        """Emit a warning to both legacy list and DiagnosticCollector."""
        self.warnings.append(message)
        from src.diagnostics import SourceLocation
        loc = SourceLocation(file=file_id, line=line, col=0) if file_id else None
        self.diagnostics.warning(code, message, loc)

    def analyze(self, file_asts: List[dict]) -> dict:
        """
        Analyze ASTs from all files.

        Args:
            file_asts: List of {"file_id": str, "ast": dict, "units": [...]}

        Returns:
            dict with global_symbols, common_blocks, call_graph, warnings
        """
        # Phase 1: Collect declarations and symbols
        for file_info in file_asts:
            file_id = file_info["file_id"]
            units = file_info.get("units", [])
            for unit in units:
                self._collect_symbols(unit, file_id)

        # Phase 2: Merge COMMON blocks
        self._merge_common_blocks()

        # Phase 3: Build call graph
        for file_info in file_asts:
            file_id = file_info["file_id"]
            units = file_info.get("units", [])
            for unit in units:
                self._build_call_graph(unit, file_id)

        # Phase 4: Detect argument mismatches
        self._detect_arg_mismatches()

        # Phase 5: Mark intrinsic calls in the AST
        self._mark_intrinsic_calls(file_asts)

        return {
            "global_symbols": self._serialize_symbols(),
            "common_blocks": self._serialize_common_blocks(),
            "call_graph": self.call_graph,
            "warnings": self.warnings,
            "diagnostics": self.diagnostics.to_json(),
        }

    def _collect_symbols(self, unit: dict, file_id: str):
        """Collect symbols from a program unit."""
        unit_type = unit.get("__type__", "")
        name = unit.get("name", "")

        if unit_type == "Program":
            pass
        elif unit_type == "Subroutine":
            self.symbols[name.lower()] = SymbolInfo(
                name=name, sym_type="SUBROUTINE", file_id=file_id,
                is_elemental=unit.get("is_elemental", False)
            )
            for p in unit.get("params", []):
                if p.get("type") == "variable":
                    pname = p["name"]
                    self.symbols[pname.lower()] = SymbolInfo(
                        name=pname, sym_type="VARIABLE", file_id=file_id
                    )
            # Register entry points as subroutines
            for entry in unit.get("entries", []):
                ename = entry.get("name", "")
                if ename:
                    self.symbols[ename.lower()] = SymbolInfo(
                        name=ename, sym_type="SUBROUTINE", file_id=file_id
                    )
        elif unit_type == "Function":
            self.symbols[name.lower()] = SymbolInfo(
                name=name, sym_type="FUNCTION",
                data_type=unit.get("return_type", ""), file_id=file_id,
                is_elemental=unit.get("is_elemental", False)
            )

        # Recurse into CONTAINS (module-contained or internally-contained subprograms)
        for child in unit.get("contains", []):
            self._collect_symbols(child, file_id)

        # Process body for type declarations
        body = unit.get("body", [])
        for stmt in body:
            self._process_stmt_symbols(stmt, file_id)

    def _process_stmt_symbols(self, stmt: dict, file_id: str):
        """Extract symbols from a statement."""
        stmt_type = stmt.get("__type__", "")

        if stmt_type == "Declaration":
            var_type = stmt.get("var_type", "")
            common_name = stmt.get("common_name", "")
            if var_type == "PARAMETER":
                return
            if var_type == "COMMON":
                # COMMON declaration: register variable with its block info
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "")
                    if vname:
                        self.symbols[vname.lower()] = SymbolInfo(
                            name=vname, sym_type="VARIABLE",
                            data_type=vi.get("type", ""), file_id=file_id,
                            is_array=len(vi.get("dimension", [])) > 0,
                            common_name=common_name or "_BLANK_",
                        )
                return
            if not var_type:
                # DIMENSION-only declaration: register if the variable has dimensions
                for vi in stmt.get("variables", []):
                    if vi.get("dimension", []):
                        vname = vi.get("name", "")
                        if vname:
                            self.symbols[vname.lower()] = SymbolInfo(
                                name=vname, sym_type="VARIABLE",
                                data_type="", file_id=file_id,
                                is_array=True
                            )
                return
            if var_type == "EXTERNAL":
                # EXTERNAL: preserve existing type, set is_external=True
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "")
                    if vname:
                        vlow = vname.lower()
                        if vlow in self.symbols:
                            self.symbols[vlow].is_external = True
                        else:
                            self.symbols[vlow] = SymbolInfo(
                                name=vname, sym_type="VARIABLE",
                                data_type="", file_id=file_id,
                                is_array=False, is_external=True
                            )
            else:
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "")
                    if vname:
                        self.symbols[vname.lower()] = SymbolInfo(
                            name=vname, sym_type="VARIABLE",
                            data_type=var_type, file_id=file_id,
                            is_array=len(vi.get("dimension", [])) > 0
                        )

    def _merge_common_blocks(self):
        """Merge COMMON block declarations across files."""
        # Group COMMON variables by block name
        blocks: dict[str, list] = {}
        for sym_name, sym in self.symbols.items():
            cn = sym.common_name
            if cn:
                if cn not in blocks:
                    blocks[cn] = []
                blocks[cn].append(sym)

        for block_name, members in blocks.items():
            cb = CommonBlockInfo(
                name=block_name,
                symbol_name=f"{block_name}_",
                members=members,
            )
            # Track file references
            files = set()
            for m in members:
                if m.file_id:
                    files.add(m.file_id)
            cb.referenced_files = sorted(files)
            self.common_blocks[block_name] = cb

    def _build_call_graph(self, unit: dict, file_id: str):
        """Build call graph from a program unit."""
        unit_type = unit.get("__type__", "")
        caller = unit.get("name", "")

        body = unit.get("body", [])
        for stmt in body:
            if stmt.get("__type__") == "Call":
                callee = stmt.get("name", "")
                self.call_graph.append({
                    "caller": caller,
                    "callee": callee,
                    "caller_file": file_id,
                })

    def _detect_arg_mismatches(self):
        """Detect argument count mismatches in calls."""
        for edge in self.call_graph:
            callee = edge.get("callee", "").lower()
            if callee in self.symbols:
                sym = self.symbols[callee]
                # Basic check: if callee is a known subroutine/function,
                # mark for future argument validation
                if sym.sym_type in ("SUBROUTINE", "FUNCTION"):
                    pass  # placeholder for detailed arg validation

    def _mark_intrinsic_calls(self, file_asts: list):
        """Walk the AST and mark FunctionCall/Call nodes as intrinsic.
        A call is intrinsic if its name is in INTRINSIC_NAMES and no
        user-defined subroutine/function overrides it."""
        for finfo in file_asts:
            for unit in finfo.get("units", []):
                self._mark_intrinsic_node(unit)
                self._mark_intrinsic_body(unit.get("body", []))
                for sub in unit.get("contains", []):
                    self._mark_intrinsic_node(sub)
                    self._mark_intrinsic_body(sub.get("body", []))

    def _mark_intrinsic_body(self, body: list):
        """Recursively walk body statements and mark intrinsic calls."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            tt = stmt.get("__type__", "")
            if tt in ("Call", "FunctionCall"):
                self._mark_intrinsic_node(stmt)
            for key in ("then_body", "else_body", "body", "cases",
                        "else_if_blocks", "args", "io_list", "targets",
                        "values", "initial_value", "expr", "items", "value",
                        "var_name", "start", "end", "step", "condition",
                        "left", "right", "operand", "iter_var"):
                child = stmt.get(key)
                if isinstance(child, list):
                    self._mark_intrinsic_body(child)
                elif isinstance(child, dict) and child.get("__type__"):
                    self._mark_intrinsic_body([child])

    def _mark_intrinsic_node(self, node: dict):
        """Set is_intrinsic=True on a Call/FunctionCall if the name is in
        INTRINSIC_NAMES and not shadowed by a user-defined symbol."""
        name = node.get("name", "").lower()
        nu = name.upper()
        if nu in INTRINSIC_NAMES and name not in self.symbols:
            node["is_intrinsic"] = True

    def _serialize_symbols(self) -> dict:
        """Serialize symbol table to JSON-compatible dict."""
        result = {"subroutines": [], "functions": [], "variables": []}
        for sym in self.symbols.values():
            entry = {
                "name": sym.name, "type": sym.data_type,
                "file_id": sym.file_id, "common_name": sym.common_name,
                "is_array": sym.is_array,
                "is_elemental": sym.is_elemental,
            }
            if sym.sym_type == "SUBROUTINE":
                result["subroutines"].append(entry)
            elif sym.sym_type == "FUNCTION":
                result["functions"].append(entry)
            else:
                result["variables"].append(entry)
        return result

    def _serialize_common_blocks(self) -> list:
        """Serialize COMMON blocks to JSON-compatible list."""
        result = []
        for name, cb in self.common_blocks.items():
            result.append({
                "name": name,
                "symbol_name": cb.symbol_name or f"{name}_",
                "max_size": cb.max_size,
                "members": [{"name": m.name, "type": m.data_type} for m in cb.members],
                "files": cb.referenced_files,
            })
        return result
