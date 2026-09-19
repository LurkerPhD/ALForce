"""
FormatCollectorPass — Collect FORMAT statement label → format string mappings.

Populates ``ctx.format_labels`` with ``{label_int: format_string}``.
Reads from ``ctx.hir_units`` (typed HIR) — no raw AST dict access.

Adjacent string literals in FORMAT (e.g. ``'abc' 'def'``) are merged into
a single literal (``'abcdef'``) to avoid undefined C++ macro tokens.
"""

from __future__ import annotations
from typing import Dict, List, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.nodes import HirFormat, HirStmt
from src.passes.hir_utils import CONSTRUCT_BODY_ATTRS


# Nested body lists come from the shared authority (round-21 audit, H-6):
# a private list made a FORMAT inside a CASE DEFAULT / ELSEWHERE invisible.
_STMT_BODY_ATTRS = CONSTRUCT_BODY_ATTRS


def _labels_key(file_id: str, unit_name: str) -> tuple:
    """Scope key for a unit's FORMAT label map.

    A statement label lives in the *executable program unit* (F2018 6.2.5);
    two files that each define a ``SCHK1`` are two unrelated scopes.  Keying
    the map by the unit NAME alone let the later file overwrite the earlier
    one's labels, so ``sblat2.f``'s ``9999`` (``A10``) was rendered with
    ``sblat3.f``'s ``A11`` and every 10-character name shifted one column
    right.  The same shape as R59: key by the unit itself, not by its name.

    ``ScopedSymbolTable`` and ``module_rename_map`` already use
    ``(file_id, unit_name)``; this is the pair's single spelling so the
    producer and the consumer cannot drift apart.
    """
    return ((file_id or ""), (unit_name or "").lower())


def _merge_adjacent_strings(fmt_str: str, str_lits: List[str]) -> str:
    """Merge adjacent Fortran string literals separated only by whitespace.

    ``'abc' 'def'`` → ``'abcdef'``
    Returns the format string with adjacent literals merged.
    """
    merged = fmt_str
    for i in range(len(str_lits) - 1):
        lit = str_lits[i]
        next_lit = str_lits[i + 1]
        idx = merged.find(lit)
        if idx < 0:
            continue
        lit_end = idx + len(lit)
        # Find the next literal after this one
        next_idx = merged.find(next_lit, lit_end)
        if next_idx < 0:
            continue
        # Check there's only whitespace between them
        gap = merged[lit_end:next_idx]
        if not gap or not gap.strip():
            # Merge: extract content, concatenate, re-quote
            content = lit[1:-1] + next_lit[1:-1]
            quote = lit[0]
            merged_lit = quote + content + quote
            merged = merged[:idx] + merged_lit + merged[next_idx + len(next_lit):]
    return merged


class FormatCollectorPass(Pass):
    """Collect FORMAT statement label → format string mappings.

    FORMAT labels are scoped per program unit in Fortran (each unit has
    its own label namespace).  We store ``{unit_name: {label: format_string}}``
    so that lowering can look up format labels using the current unit's
    context — preventing collisions when different units reuse the same
    label number with different format strings.
    """

    name = "format-collector"
    description = "Collect FORMAT label → format string mappings"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"format_labels"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        format_labels: Dict[tuple, Dict[int, str]] = {}

        for hu in ctx.hir_units:
            unit_labels: Dict[int, str] = {}
            self._scan_hir_body(hu.body, unit_labels)
            for child in hu.contains:
                self._scan_hir_body(child.body, unit_labels)
            if unit_labels:
                # Keyed by (file_id, unit name), NOT by the unit name alone.
                # See ``_labels_key`` for why the name alone loses labels.
                format_labels[_labels_key(hu.file_id, hu.name)] = unit_labels

        ctx.format_labels = format_labels
        return PassResult.success(input_data)

    def _scan_hir_body(self, body: list, result: Dict[int, str]) -> None:
        """Walk HIR statements, collecting FORMAT label→string mappings."""
        for stmt in body:
            if not isinstance(stmt, HirStmt):
                continue
            if isinstance(stmt, HirFormat):
                label = stmt.label
                fmt_str = stmt.format_string
                if label:
                    str_lits = stmt.string_lits
                    if str_lits and isinstance(str_lits, list) and len(str_lits) >= 2:
                        fmt_str = _merge_adjacent_strings(fmt_str, str_lits)
                    result[label] = fmt_str
            # Recurse into nested bodies (IF blocks, DO loops, etc.)
            for attr in _STMT_BODY_ATTRS:
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    self._scan_hir_body(nested, result)
