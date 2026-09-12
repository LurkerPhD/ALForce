"""Shared HIR-derived ENTRY-name authority.

"Which names are this unit's ENTRY points" is a per-unit fact consumed by
several passes and lowerers (``LowerToCppIRPass`` shadow-collision survey,
per-unit ENTRY context, ``CallABIClassifierPass``, ``entry_hir``).  All of
them walked ``{e.name.lower() for e in hu.entries}`` independently; this is
the single traversal (AGENTS.md rule 8: one authority, every consumer
imports it).
"""

from __future__ import annotations
from typing import Set

from src.hir.nodes import HirUnit


def entry_names_of(hu: HirUnit) -> Set[str]:
    """Lowercased ENTRY point names of *hu* (empty set when none)."""
    return {e.name.lower() for e in getattr(hu, "entries", [])}
