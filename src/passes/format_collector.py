"""
FormatCollectorPass — Collect FORMAT statement label → format string mappings.

Populates ``ctx.format_labels`` with ``{label_int: format_string}``.
Reads from ``ctx.hir_units`` (typed HIR) — no raw AST dict access.
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirFormat, HirStmt


# Fields on HirStmt subclasses that contain nested body lists to recurse into.
_STMT_BODY_ATTRS = ('then_body', 'else_body', 'body')


class FormatCollectorPass(Pass):
    """Collect FORMAT statement label → format string mappings."""

    name = "format-collector"
    description = "Collect FORMAT label → format string mappings"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"format_labels", "fmt_pad_info"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        format_labels: Dict[int, str] = {}
        fmt_pad_info: Dict[int, str] = {}  # label → format string with F2C_FMT_PAD markers

        for hu in ctx.hir_units:
            self._scan_hir_body(hu.body, format_labels, fmt_pad_info)
            for child in hu.contains:
                self._scan_hir_body(child.body, format_labels, fmt_pad_info)

        ctx.format_labels = format_labels
        ctx.fmt_pad_info = fmt_pad_info
        return PassResult.success(input_data)

    def _scan_hir_body(self, body: list, result: Dict[int, str],
                       pad_info: Dict[int, str]):
        """Walk HIR statements, collecting FORMAT label→string mappings."""
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue
            if isinstance(stmt, HirFormat):
                label = stmt.label
                fmt_str = stmt.format_string
                if label:
                    result[label] = fmt_str
                    # Check for fixed-format padding (string_lits from lexer)
                    str_lits = stmt.string_lits
                    if str_lits and isinstance(str_lits, list) and len(str_lits) >= 2:
                        # Rebuild format string with F2C_FMT_PAD markers
                        pad_str = fmt_str
                        for lit in reversed(list(str_lits)):
                            idx = pad_str.rfind(lit)
                            if idx >= 0:
                                idx2 = idx + len(lit)
                                if idx2 < len(pad_str) and pad_str[idx2] == ' ':
                                    pad_str = pad_str[:idx2] + '" F2C_FMT_PAD "' + pad_str[idx2 + 1:]
                        pad_info[label] = pad_str
            # Recurse into nested bodies (IF blocks, DO loops, etc.)
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._scan_hir_body(nested, result, pad_info)
