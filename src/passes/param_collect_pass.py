"""
ParamCollectPass — collect PARAMETER constants for file-scope emission.

Populates ``ctx.param_globals``: List of (name, cpp_type, init_value,
source_file) tuples.  Reads from ``ctx.hir_units`` (HIR) instead of the
raw AST dict.
"""

from __future__ import annotations
from typing import Dict, Optional, Any, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.cpp_ir.cpp_types import (CppType, CppFundamentalType, CppStringType)
from src.type_mapping import TypeMappingFlags, fortran_to_cpp_type
from src.hir.nodes import (
    HirDeclaration, HirLiteral,
)
from src.hir.implicit import collect_implicit_rules
from src.param_expr import resolve_hir_param_expr, seed_param_values_from_imports


class ParamCollectPass(Pass):
    """Collect PARAMETER constants for file-scope emission."""

    name = "param-collect"
    description = "Collect PARAMETER constants for file-scope emission"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "external_module_use"}
    produces: Set[str] = {"param_globals"}

    def __init__(self) -> None:
        self._param_values = {}
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        result = []
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        self._param_values = {}

        # A PARAMETER is a program-unit-scoped compile-time constant: a
        # same-named PARAMETER in a DIFFERENT file is an independent entity
        # (Fortran emits no link-time symbol for a named constant; cross-unit
        # module PARAMETERs are inlined at their use sites — ModuleUsePass).
        # Deduplicate per source file only, so every file keeps its OWN
        # declarations instead of merging them into one project-wide symbol
        # (gap_char_param_global_ref).
        seen_by_file: Dict[str, set] = {}
        for hu in ctx.hir_units:
            ctx.global_symbols.set_current_unit(hu.name.lower())
            # Seed the constant table with THIS unit's USE-imported module
            # PARAMETERs so a local PARAMETER initializer that references one
            # (REAL*8, PARAMETER :: ALPHA = ONE, where ONE is USE CONSTANTS_1)
            # resolves — otherwise ALPHA's init renders empty and the whole
            # PARAMETER is dropped, leaving bare alpha/beta references
            # (gap_param_refs_module_param / MYSTRAN EPSCALC).
            seed_param_values_from_imports(
                self._param_values, ctx.external_module_use,
                hu.file_id, hu.name.lower())
            self._scan_hir_unit(hu, result, flags, ctx, seen_by_file)
        ctx.global_symbols.set_current_unit(None)

        ctx.param_globals = result
        return PassResult.success(input_data, diagnostics=self._dc)

    def _scan_hir_unit(self, hu, result: list, flags: TypeMappingFlags,
                        ctx: PassContext = None,
                        seen_by_file: dict = None,
                        host_name: str = None) -> None:
        # Resolve PARAMETER definition names in the unit that DECLARES them:
        # run() entered the top-level unit, but the recursion into CONTAINS
        # children must switch to the child's own scope (host association
        # via *host_name*) — otherwise a child-local PARAMETER whose name
        # collides with a global procedure resolves the file-scope emission
        # name against the host module's scope and falls through to the
        # global procedure symbol (gap_param_proc_name_collision: emitted
        # `static f2c_r8 zero_` while the use sites read the local `zero`).
        if ctx is not None:
            ctx.global_symbols.set_current_unit(
                hu.name.lower() if hu.name else None, host_name=host_name)
        src_file = getattr(hu, 'source_file', None) or "_unknown_"
        if seen_by_file is not None:
            seen = seen_by_file.setdefault(src_file, set())
        else:
            seen = set()
        body = hu.body

        self._collect_simple_int_params(body)

        # Second pass: collect all PARAMETER values with full expression resolution
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "PARAMETER" and "PARAMETER" not in [a.upper() for a in stmt.attributes]:
                continue

            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if not vname or init_expr is None:
                    continue
                self._collect_param_symbol(
                    sym, stmt, hu, vname, init_expr, flags, ctx, result, seen)

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(
                child, result, flags, ctx, seen_by_file,
                host_name=hu.name.lower() if hu.name else None)

    def _collect_simple_int_params(self, body) -> None:
        """First pass: collect simple integer PARAMETER values."""
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            if stmt.var_type != "PARAMETER" \
                    and "PARAMETER" not in [
                        a.upper() for a in stmt.attributes]:
                continue
            for sym in stmt.variables:
                vname = sym.name.lower()
                init_expr = sym.init_value
                if vname and init_expr is not None \
                        and isinstance(init_expr, HirLiteral) \
                        and init_expr.lit_type == "INTEGER":
                    self._param_values[vname] = init_expr.value

    def _collect_param_symbol(self, sym, stmt, hu, vname, init_expr, flags,
                              ctx, result, seen) -> None:
        """Second pass: collect one PARAMETER with full expression resolution."""
        if vname in seen:
            return
        seen.add(vname)
        cpp_type = self._param_target_type(sym, stmt, vname, ctx, flags, hu)
        init_str = self._resolve_hir_expr(init_expr, flags, cpp_type)
        if init_str:
            self._param_values[vname] = init_str
        # The entry carries its declaring file: PARAMETERs are per-file
        # entities (a same-named PARAMETER in another file is independent),
        # and file-scope emission must know which file owns which entry.
        src_file = getattr(hu, 'source_file', None)
        # Resolve the file-scope definition name against the DECLARING unit's
        # scope (run() has set current_unit to *hu*) and carry it in the
        # entry.  Re-resolving it later against an arbitrary current unit
        # (e.g. the last-lowered unit of the file) would follow a same-named
        # SAVE local whose cpp_name was disambiguated for a file-scope
        # collision (gap_param_save_static_same_file).
        _gs_sym = ctx.global_symbols.get(vname) if ctx else None
        _cpp_name = (_gs_sym.cpp_name if _gs_sym and _gs_sym.cpp_name
                     else vname)
        result.append((vname, cpp_type, init_str, src_file, _cpp_name))

    def _param_target_type(self, sym, stmt, vname, ctx, flags, hu=None) -> CppType:
        """Resolve a PARAMETER's target CppType (symbol or declaration)."""
        gs_sym = ctx.global_symbols.get(vname) if ctx else None
        if gs_sym and gs_sym.cpp_type:
            return gs_sym.cpp_type
        # Meta declarations (PARAMETER etc.) carry fortran_type="" and the
        # implicit-typing resolver only mints a type for a name it actually
        # saw referenced in an expression — so a PARAMETER that nothing else
        # uses (e.g. one referenced only by a DATA statement) arrives with no
        # resolved type.  A PARAMETER is a DECLARATION entity: its type is
        # the explicit type declaration or, failing that, the unit's IMPLICIT
        # rules for the name's first letter — never whatever another
        # statement happens to do (audit round-17 F-2).  Same authority the
        # FUNCTION-return path (ImplicitResolverPass) reads.
        kind = stmt.kind
        ft = sym.fortran_type
        if not ft:
            rules, _is_implicit_none = collect_implicit_rules(hu) \
                if hu is not None else ({}, False)
            # A rule value is a ``(type, kind)`` tuple (the module also
            # tolerates the bare type string historical form), so normalize
            # before unpacking — a bare string would otherwise split into two
            # characters and mint a garbage type.  Same shape handling as the
            # FUNCTION-return consumer (ImplicitResolverPass._fort_str_to_cpp).
            rule = rules.get(vname[:1], ("INTEGER", 0))
            if isinstance(rule, (tuple, list)):
                ft = rule[0]
                implicit_kind = rule[1] if len(rule) > 1 else 0
            else:
                ft, implicit_kind = rule, 0
            # An explicit IMPLICIT kind (IMPLICIT REAL*8 (A-H,O-Z)) must not
            # be silently demoted to the default width.
            kind = kind or implicit_kind or 0
        ft = ft or "INTEGER"
        from src.ast_nodes import FortranType
        if ft.startswith("CHARACTER"):
            cl = 0
            if isinstance(sym.cpp_type, CppStringType):
                cl = sym.cpp_type.length
            return CppStringType(length=cl) if cl > 0 \
                else CppFundamentalType("char", 1)
        ft_obj = FortranType.from_decl(ft, kind, 0)
        return fortran_to_cpp_type(ft_obj, flags)

    def _resolve_hir_expr(self, expr, flags, target_cpp_type: Optional[Any] = None) -> str:
        """Resolve a PARAMETER initializer expression to a C++ literal string.

        Operates on HIR expression nodes, not raw AST dicts.  Rendering
        itself lives in the shared ``src/param_expr`` module (the
        single authority for HIR constant-expression rendering — reused by
        ModuleUsePass for USE-imported module PARAMETER inlining), so the
        file-scope and cross-file paths can never diverge on what a constant
        expression renders to.
        """
        if expr is None:
            return ""
        return resolve_hir_param_expr(
            expr, param_values=self._param_values,
            target_cpp_type=target_cpp_type) or ""
