"""
GenericInterfaceResolvePass — resolve generic interface calls to specific procedures.

Runs AFTER ParamTypeResolutionPass (param cpp_types resolved) and
BEFORE ForwardDeclPass (so no spurious forward decls are generated).

Walks HIR units and replaces HirCall/HirFunctionCall targets that
reference generic interface names (from ctx.interface_map) with the
correct specific procedure name, matched by argument types.

This is pure analysis + simple string-name rewrite — no lowering.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set, Union

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.implicit import default_implicit_type_name
from src.abi.names import (default_int_type_name, default_real_type_name,
                           default_logical_type_name, complex_ctor_name)
from src.hir.nodes import (
    HirUnit, HirStmt, HirCall, HirCallArg,
    HirFunctionCall, HirVariable, HirLiteral,
)


class GenericInterfaceResolvePass(Pass):
    """Resolve generic interface calls to specific procedures.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: HirCall.name / HirFunctionCall.name rewritten)
    """

    name = "generic-interface-resolve"
    description = "Resolve generic interface calls to specific procedures"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"interface_map", "hir_units", "global_symbols"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        interface_map: Dict[str, List[str]] = ctx.interface_map or {}
        if not interface_map:
            return PassResult.success(input_data)

        h_units = ctx.hir_units or []
        gs = ctx.global_symbols

        # ── Index contained subprograms for type lookup ──
        contained_index: Dict[str, HirUnit] = {}
        for hu in h_units:
            for child in getattr(hu, 'contains', []):
                cname = child.name.lower()
                if cname:
                    contained_index[cname] = child

        # ── Build variable → CppType name cache ──
        type_cache: Dict[str, str] = {}
        for name, sym in gs.items():
            if sym.cpp_type is not None and hasattr(sym.cpp_type, 'name') and sym.cpp_type.name:
                type_cache[name] = sym.cpp_type.name

        # ── Process each HirUnit ──
        for hu in h_units:
            self._walk_body(hu.body, interface_map, contained_index, type_cache,
                            ctx.int_width, ctx.real_width)
            for child in getattr(hu, 'contains', []):
                self._walk_body(child.body, interface_map, contained_index, type_cache,
                            ctx.int_width, ctx.real_width)

        return PassResult.success(input_data)

    def _walk_body(self, body: List[HirStmt], interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4) -> None:
        """Walk body statements, resolving generic calls in-place."""
        for stmt in body:
            self._walk_stmt(stmt, interface_map, contained_index, type_cache,
                        int_width, real_width)

    def _walk_stmt(self, stmt: HirStmt, interface_map: Dict[str, List[str]],
                   contained_index: Dict[str, HirUnit], type_cache: Dict[str, str],
                   int_width: int = 4, real_width: int = 4) -> None:
        """Recurse into HirCall, HirIf bodies, HirAssignment values, etc."""
        if isinstance(stmt, HirCall):
            self._resolve_call(stmt, interface_map, contained_index, type_cache,
                               int_width, real_width)

        # Recurse into nested statement lists
        for attr in ('body', 'then_body', 'else_body', 'else_if_blocks'):
            children = getattr(stmt, attr, None) or []
            if isinstance(children, list):
                self._walk_body(children, interface_map, contained_index, type_cache,
                                int_width, real_width)

        # HirAssignment value may contain HirFunctionCall
        if hasattr(stmt, 'value') and isinstance(stmt.value, HirFunctionCall):
            self._resolve_call(stmt.value, interface_map, contained_index, type_cache,
                               int_width, real_width)

        # IoStatement io_list may contain HirFunctionCall
        if hasattr(stmt, 'io_list'):
            for item in stmt.io_list or []:
                if isinstance(item, HirFunctionCall):
                    self._resolve_call(item, interface_map, contained_index, type_cache,
                                       int_width, real_width)

    def _resolve_call(self, call: Union[HirCall, HirFunctionCall],
                      interface_map: Dict[str, List[str]],
                      contained_index: Dict[str, HirUnit],
                      type_cache: Dict[str, str],
                      int_width: int = 4, real_width: int = 4) -> None:
        """If the call targets a generic interface, resolve to specific procedure."""
        cname = call.name.lower()
        specific_procs = interface_map.get(cname)
        if not specific_procs:
            return

        arg_types = self._get_arg_types(call, type_cache, int_width, real_width)
        if not arg_types:
            return

        matched = self._match_procedure(specific_procs, arg_types, contained_index)
        if matched:
            call.name = matched

    @staticmethod
    def _get_arg_types(call: Union[HirCall, HirFunctionCall],
                       type_cache: Dict[str, str],
                       int_width: int = 4, real_width: int = 4) -> Optional[List[str]]:
        """Get C++ type names for each argument in the call."""
        arg_types: List[str] = []
        for a in call.args:
            expr = a.expr if isinstance(a, HirCallArg) else a
            if expr is None:
                arg_types.append("void")
            elif isinstance(expr, HirVariable):
                vname = expr.name.lower()
                atype = type_cache.get(vname)
                if atype:
                    arg_types.append(atype)
                else:
                    # Fallback: implicit typing
                    arg_types.append(default_implicit_type_name(vname))
            elif isinstance(expr, HirLiteral):
                lit_type = expr.lit_type
                # A literal's type is the file's DEFAULT kind, so the name
                # must carry THAT width — a hardcoded f2c_i4 fails to match
                # an f2c_i8 specific procedure under -i8.
                if lit_type == 'INTEGER':
                    arg_types.append(default_int_type_name(int_width))
                elif lit_type == 'REAL':
                    arg_types.append(default_real_type_name(real_width))
                elif lit_type == 'COMPLEX':
                    arg_types.append(complex_ctor_name(True))
                elif lit_type == 'LOGICAL':
                    arg_types.append(default_logical_type_name(int_width))
                else:
                    arg_types.append(default_int_type_name(int_width))
            else:
                return None  # Complex expression — can't resolve
        return arg_types

    @staticmethod
    def _match_procedure(specific_procs: List[str], arg_types: List[str],
                         contained_index: Dict[str, HirUnit]) -> Optional[str]:
        """Find the first specific procedure whose param types match arg types."""
        for sp in specific_procs:
            child = contained_index.get(sp)
            if not child:
                continue
            params = child.params
            if len(params) != len(arg_types):
                continue
            match = True
            for hp, atype in zip(params, arg_types):
                if hp.cpp_type is None:
                    match = False
                    break
                pname = hp.cpp_type.name if hasattr(hp.cpp_type, 'name') else None
                if pname != atype:
                    match = False
                    break
            if match:
                return sp
        return None
