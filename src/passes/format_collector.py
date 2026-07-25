"""
FormatCollectorPass — Collect FORMAT statement label → format string mappings.

Populates ``ctx.format_labels`` with ``{label_int: format_string}``.
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult


class FormatCollectorPass(Pass):
    """Collect FORMAT statement label → format string mappings."""

    name = "format-collector"
    description = "Collect FORMAT label → format string mappings"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        format_labels: Dict[int, str] = {}
        fmt_pad_info: Dict[int, str] = {}  # label → format string with F2C_FMT_PAD markers

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, format_labels, fmt_pad_info)

        ctx.format_labels = format_labels
        ctx.fmt_pad_info = fmt_pad_info
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: Dict[int, str],
                   pad_info: Dict[int, str]):
        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Format":
                label = stmt.get("label", 0)
                fmt_str = stmt.get("format_string", "")
                if label:
                    result[label] = fmt_str
                    # Check for fixed-format padding (string_lits from lexer)
                    str_lits = stmt.get("_string_lits")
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
        for child in unit.get("contains", []):
            self._scan_unit(child, result, pad_info)
