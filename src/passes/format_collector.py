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

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._scan_unit(unit, format_labels)

        ctx.format_labels = format_labels
        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, result: Dict[int, str]):
        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Format":
                label = stmt.get("label", 0)
                fmt_str = stmt.get("format_string", "")
                if label:
                    result[label] = fmt_str
        for child in unit.get("contains", []):
            self._scan_unit(child, result)
