"""Fortran default implicit typing — single source of truth.

Fortran's implicit typing rule (F77): a name whose first letter is in the
range I-N defaults to INTEGER, all other letters default to REAL, unless a
per-unit IMPLICIT statement or ``IMPLICIT NONE`` overrides it.

This module is the ONE definition of that rule.  It lives in the HIR layer
so both ``passes/`` (implicit_resolver, symbol_collector, ...) and
``lowering/`` (entry_hir, ...) can consume it without crossing the
passes ↔ lowering layer boundary.

The C++ runtime type names produced here are delegated to
``src.type_mapping`` (itself the single source for Fortran → C++ types).
"""

from __future__ import annotations
from typing import Dict, Optional, Tuple, Union

from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.pipeline_utils import PipelineError
from src.ast_nodes import FortranType
from src.cpp_ir.cpp_types import CppFundamentalType
from src.hir.nodes import HirUnit


def _rule(base: Union[str, Tuple[str, int]], kind: int = 0) -> Tuple:
    """Normalize an implicit-rule value to ``(type, kind[, len_spec])``.

    Rule values are ``(type, kind)`` tuples — kind 0 = the default width
    (audit round 9 F2 threads an explicit ``IMPLICIT REAL*8`` kind into the
    rule).  Accepts a bare type string (historical form) and the JSON
    round-trip ``[type, kind]`` list form for robustness.

    A CHARACTER rule whose length is not a constant at parse time carries a
    THIRD element — the parser's ``len_spec`` dict, which spells the length
    that ``kind`` can only mark as not stated (see
    ``parser._parse_implicit_type_spec_selector``).  It is preserved here so
    the entity-level reader sees it; the consumers that only ask for
    ``(type, kind)`` read the first two elements and keep working.
    """
    if isinstance(base, (tuple, list)) and len(base) >= 2:
        return tuple(base)
    return (base, kind)


# Default F77 rules use the (type, kind) tuple form throughout.
_DEFAULT_IMPLICIT: Dict[str, tuple] = {}
for _c in range(ord('a'), ord('z') + 1):
    _letter = chr(_c)
    if _letter in 'ijklmn':
        _DEFAULT_IMPLICIT[_letter] = ("INTEGER", 0)
    else:
        _DEFAULT_IMPLICIT[_letter] = ("REAL", 0)


def default_implicit_rules() -> Dict[str, tuple]:
    """Copy of the F77 default implicit-type table (first letter → type)."""
    return dict(_DEFAULT_IMPLICIT)


def collect_implicit_rules(hu: HirUnit,
                           inherited: Optional[Dict[str, Tuple[str, int]]] = None,
                           inherited_none: bool = False
                           ) -> Tuple[Dict[str, Tuple[str, int]], bool]:
    """Walk a unit's IMPLICIT declarations once — shared authority.

    Returns ``(rules, is_implicit_none)``.  ``rules`` starts from the F77
    defaults and applies every explicit IMPLICIT statement; an ``IMPLICIT
    NONE`` clears it (``is_implicit_none=True``).  Consumers:
      - implicit_resolver — the unit's ACTUAL rules (NONE clears).
      - symbol_collector — default-rule fallback for declared-but-untyped
        names (keeps defaults when NONE, via ``rules or default`` at the
        call site).
    The single traversal lives here (the src/hir/params.py precedent) so
    no pass re-implements the walk.

    ``inherited`` / ``inherited_none`` are the ENCLOSING unit's answer, for
    a CONTAINS child: implicit typing is HOST ASSOCIATED (F2018 19.3.1), so
    a module's ``IMPLICIT CHARACTER(LEN=*)(Q)`` types its contained
    procedures' undeclared dummies too, and a host's ``IMPLICIT NONE``
    applies inside them.  The child's OWN statements are applied over that
    base, so a child's IMPLICIT statement augments / overrides the host's.
    A top-level unit passes neither and starts from the F77 defaults.
    """
    from src.hir.nodes import HirDeclaration
    rules = dict(inherited) if inherited is not None \
        else default_implicit_rules()
    is_implicit_none = bool(inherited_none)
    for stmt in hu.body:
        if not isinstance(stmt, HirDeclaration):
            continue
        if stmt.var_type == "IMPLICIT":
            ir = stmt.implicit_rules
            if isinstance(ir, (list, dict)) and len(ir) == 0:
                is_implicit_none = True
                rules = {}
            elif isinstance(ir, dict) and ir:
                rules.update({k: _rule(v) for k, v in ir.items()})
    return rules, is_implicit_none


def default_implicit_base(name: str) -> str:
    """F77 default implicit type (base string) for a variable name.

    I-N → INTEGER, every other letter → REAL.  An empty name defaults to
    INTEGER (the historical per-site fallback).  Lowercases so the rule is
    case-insensitive, matching Fortran semantics.
    """
    first = name[0].lower() if name else 'i'
    _v = _DEFAULT_IMPLICIT.get(first, ("REAL", 0))
    return _v[0] if isinstance(_v, (tuple, list)) else _v


def default_implicit_cpp_type(name: str, int_width: int = 4,
                              real_width: int = 4) -> CppFundamentalType:
    """C++ fundamental type for a name's default implicit Fortran type.

    Widths come from the caller's compiler flags (``ctx.int_width`` /
    ``ctx.real_width``); the runtime type name is delegated to
    ``type_mapping`` so the name stays single-sourced.

    The F77 default bases are scalar (INTEGER/REAL/COMPLEX), so
    ``_map_type`` always takes the scalar path and the result is a
    ``CppFundamentalType``.  ``_map_type`` is only annotated as ``CppType``
    because its other callers reach CppArrayType/CppStringType — the
    narrowing is asserted rather than cast so a future non-scalar base fails
    loudly at its definition instead of silently mistyping here.
    """
    base = default_implicit_base(name)
    flags = TypeMappingFlags(int_width=int_width, real_width=real_width)
    cpp_type = fortran_to_cpp_type(FortranType(base=base), flags)
    if not isinstance(cpp_type, CppFundamentalType):
        raise PipelineError(
            f"default implicit type for {name!r} (base {base!r}) mapped to "
            f"{type(cpp_type).__name__}, expected a CppFundamentalType")
    return cpp_type


def default_implicit_type_name(name: str) -> str:
    """C++ runtime type name for a name's default implicit Fortran type."""
    return default_implicit_cpp_type(name).name
