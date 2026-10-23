"""
Cray pointer resolver pass.

Walks ctx.global_symbols and ctx._cray_pointer_map (populated by
SymbolCollectorPass) and writes is_cray_pointee / cray_pointer_name
onto each HirSymbol.  Also performs Cray-pointer semantic checks
(audit finding #9): pointer must be a scalar integer, pointee must not
be DATA-initialized, pointee must not be ALLOCATABLE/TARGET.

After this pass, lowering no longer needs ctx._cray_pointer_map.
"""

from __future__ import annotations
from typing import Dict, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.cpp_types import is_integer_cpp_type
from src.hir.nodes import HirSymbol


class CrayPointerResolverPass(Pass):
    """Resolve Cray pointer relationships onto HirSymbol nodes.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: ctx.global_symbols updated)
    """

    name = "cray-pointer-resolver"
    description = "Write Cray pointee info onto HirSymbol nodes"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_cray_pointer_map", "global_symbols"}
    produces: Set[str] = {"global_symbols", "cray_pointer_names",
                          "cray_pointee_names", "cray_ptr_to_pointees",
                          "cray_ptr_to_pointees_by_unit"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cray_map = ctx._cray_pointer_map
        if not cray_map:
            return PassResult.success(input_data)

        self._dc = DiagnosticCollector()
        gs = ctx.global_symbols
        # (unit, pointer) → pointees, taken from the POINTER statements
        # THEMSELVES.  This is the authority the per-unit question needs and
        # it is only available here: ``cray_map`` is keyed by the unit that
        # WROTE each statement, while the symbol the annotation below lands on
        # is decided by where the pointee happened to be declared — a bare
        # ``EXTERNAL`` pointee has only a GLOBAL symbol, so reading the unit
        # back off the symbol loses it.
        ptr_to_pointees_by_unit: Dict[tuple, Set[str]] = {}
        # The map is keyed by (unit, pointee) so that same-named pointees in
        # different program units annotate their OWN scope's symbol instead of
        # whichever scope happens to win the flat lookup.
        for (uname, pointee_name), ptr_name in cray_map.items():
            ptr_to_pointees_by_unit.setdefault(
                ((uname or "").lower(), ptr_name.lower()),
                set()).add(pointee_name.lower())
            gs.set_current_unit(uname or None)
            sym = gs.lookup_current(pointee_name.lower())
            if sym is None:
                sym = gs.lookup_global(pointee_name.lower())
            if sym:
                sym.is_cray_pointee = True
                sym.cray_pointer_name = ptr_name.lower()
                self._check_pointee(sym, pointee_name, uname)
            ptr_sym = gs.lookup_current(ptr_name.lower()) or \
                gs.lookup_global(ptr_name.lower())
            if ptr_sym is not None:
                self._check_pointer(ptr_sym, ptr_name, uname)
        gs.set_current_unit(None)

        # Every read below walks EACH SCOPE, never the merged view.
        #
        # The annotation above is per scope on purpose (``(unit, pointee)``
        # is the key), so the merged view answers with whichever scope was
        # merged LAST — usually a USE-imported copy in a consuming unit,
        # which carries no annotation at all.  Reading it therefore saw NO
        # Cray pointee whenever the declaration lived in a module, and the
        # pointee was emitted as an owning array instead of a view over the
        # pointer (measured: gap_dg_cray_pointers_5, whose
        # ``pointer (ipt, var)`` sits in a module and whose
        # ``ipt = loc(arr)`` then never produced a ``set_ptr``).
        _each_scope = list(gs.items_each_scope())

        # Also set storage_class for cray pointees
        for _unit, _name, sym in _each_scope:
            if sym.is_cray_pointee:
                sym.storage_class = "CRAY_POINTEE"
            elif sym.is_common:
                sym.storage_class = "COMMON"
            elif sym.is_parameter:
                sym.storage_class = "PARAM"
            elif not sym.storage_class:
                sym.storage_class = "LOCAL"

        # Pre-compute the set of pointer variable names that carry a pointee.
        # Lowering checks membership instead of scanning all symbols per
        # variable (O(n²) → O(1) lookups).
        ctx.cray_pointer_names = {
            sym.cray_pointer_name for _unit, _name, sym in _each_scope
            if sym.is_cray_pointee and sym.cray_pointer_name
        }
        # Pre-compute the project-wide pointee structures lowering needs.
        # decl_hir's implicit-decl builder used to re-derive these from
        # ``gs.items()`` once per unit — O(total symbols) per file, quadratic
        # over a large project (the same anti-pattern as _add_unit_safe_name_decls).
        # The resolver runs once, so computing them here is the LLVM-style
        # authoritative structure lowering reads.
        ctx.cray_pointee_names = {
            name for _unit, name, sym in _each_scope
            if sym.is_cray_pointee and sym.cray_pointer_name
        }
        # …and the same relation PER UNIT.  A POINTER statement is what
        # introduces its pointee into the declaring unit (R853), so "which
        # pointees does THIS unit have?" is answerable only from that unit's
        # own declarations — never from a project-wide name set.  Collapsing
        # the map to ``pointer -> pointees`` dropped exactly that, and the
        # consumer (``decl_hir._cray_extra_ptr_decls``) then fell back to
        # asking whether the pointee NAME happened to have a symbol in the
        # unit scope.  A pointee declared only by a bare ``EXTERNAL`` has a
        # GLOBAL symbol and no unit-scope one (``integer, external :: fnpte``
        # creates a local; ``external subpte`` does not), so the pointer to
        # it was left undeclared while its sibling was not — one unit, two
        # pointees, opposite answers (measured: gap_dg_cray_pointers_7's
        # ``subptr``, "was not declared in this scope").
        ptr_to_pointees: Dict[str, Set[str]] = {}
        for _unit, name, sym in _each_scope:
            if sym.is_cray_pointee and sym.cray_pointer_name:
                ptr_to_pointees.setdefault(
                    sym.cray_pointer_name.lower(), set()).add(name.lower())
        ctx.cray_ptr_to_pointees = ptr_to_pointees
        ctx.cray_ptr_to_pointees_by_unit = ptr_to_pointees_by_unit

        return PassResult.success(input_data, diagnostics=self._dc)

    # ── Semantic checks (audit finding #9) ─────────────────────────

    def _check_pointer(self, ptr_sym: HirSymbol, ptr_name: str, uname: str) -> None:
        """A Cray pointer must be a scalar integer variable."""
        if getattr(ptr_sym, 'is_array', False):
            self._dc.warning(
                "W030",
                f"Cray pointer '{ptr_name}' must be a scalar integer; "
                f"array pointer is not supported",
                SourceLocation(file=uname or ""),
            )
        if ptr_sym.cpp_type is not None and \
                not is_integer_cpp_type(ptr_sym.cpp_type):
            self._dc.warning(
                "W031",
                f"Cray pointer '{ptr_name}' must be an integer variable "
                f"(declared as {getattr(ptr_sym.cpp_type, 'name', '?')})",
                SourceLocation(file=uname or ""),
            )

    def _check_pointee(self, sym: HirSymbol, pointee_name: str, uname: str) -> None:
        """A Cray pointee must not be DATA-initialized nor ALLOCATABLE/TARGET."""
        if getattr(sym, 'init_value', None) is not None or \
                sym.init_value_str:
            self._dc.warning(
                "W032",
                f"Cray pointee '{pointee_name}' must not be initialized "
                f"(no DATA / init value)",
                SourceLocation(file=uname or ""),
            )
        if getattr(sym, 'is_allocatable', False):
            self._dc.warning(
                "W033",
                f"Cray pointee '{pointee_name}' must not be ALLOCATABLE",
                SourceLocation(file=uname or ""),
            )
        if getattr(sym, 'is_f90_target', False):
            self._dc.warning(
                "W034",
                f"Cray pointee '{pointee_name}' must not have TARGET attribute",
                SourceLocation(file=uname or ""),
            )
