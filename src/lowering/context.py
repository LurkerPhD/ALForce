"""
Lowering context: holds all shared state needed by Fortran→CppIR lowering passes.

Replaces the monolithic ``FortranToCppTransformer`` state.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any

from src.symbol_table import SymbolTable
from src.cpp_ir.nodes import CppCommonBlock
from src.diagnostics import DiagnosticCollector


@dataclass
class LoweringContext:
    """Shared state for all lowering sub-passes.

    All fields are populated by upstream analysis passes (SymbolCollectorPass,
    ImplicitResolverPass, etc.) before lowering begins.
    """

    # ── Type system ──
    int_width: int = 4
    real_width: int = 4
    name_suffix: str = ""
    fortran_compiler: str = "gfortran"
    fno_automatic: bool = False

    # ── Symbol table ──
    symtab: Optional[SymbolTable] = None

    # ── Cross-file data ──
    global_symbols: Dict[str, Any] = field(default_factory=dict)
    common_blocks: Dict[str, CppCommonBlock] = field(default_factory=dict)
    call_graph: List[Any] = field(default_factory=list)

    # ── Per-file context (set before each file) ──
    current_file_id: str = ""
    module_proc_map: Dict[str, str] = field(default_factory=dict)

    # ── Pre-computed analysis data ──
    assumed_char_params: Dict[str, List[int]] = field(default_factory=dict)
    call_arg_counts: Dict[str, int] = field(default_factory=dict)
    func_def_file: Dict[str, str] = field(default_factory=dict)
    file_id_to_header: Dict[str, str] = field(default_factory=dict)
    format_labels: Dict[int, str] = field(default_factory=dict)
    common_blocks_ir: List[Any] = field(default_factory=list)
    equiv_groups_cache: Dict[int, List[Dict]] = field(default_factory=dict)
    type_decls_cache: Dict[str, Dict] = field(default_factory=dict)
    file_includes_cache: Dict[str, List[str]] = field(default_factory=dict)
    param_globals: List[tuple] = field(default_factory=list)
    blockdata_constructors: List[Any] = field(default_factory=list)

    # ── Diagnostics ──
    diagnostics: Optional[DiagnosticCollector] = None

    # ── Per-unit mutable state ──
    emitted_labels: set = field(default_factory=set)
    cat_counter: int = 0
    pending_global_decls: List[Any] = field(default_factory=list)
    local_common_blocks: List[CppCommonBlock] = field(default_factory=list)
    contained_lambda_names: set = field(default_factory=set)

    # ── File-level results (accumulated during lowering) ──
    extern_blocks: List[Any] = field(default_factory=list)
    global_vars: List[Any] = field(default_factory=list)
    common_refs: List[CppCommonBlock] = field(default_factory=list)
    forward_decls: List[Any] = field(default_factory=list)
    includes: List[str] = field(default_factory=list)
