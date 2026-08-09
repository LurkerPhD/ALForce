"""
COMMON DATA initialization pass (CppIR post-processing).

After lowering, injects COMMON block DATA initialization into the
main() function body. Scans ctx._common_data_init (populated during
lowering by DATA statements on COMMON variables), finds the
corresponding COMMON blocks, and emits declarations + F2C_COMMON
bindings + init assignments.

This runs AFTER LowerToCppIRPass but BEFORE emission.
"""

from __future__ import annotations
import re
from typing import List

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import (CppTranslationUnit, CppFunction,
    CppVarDecl, CppExprStmt, CppStatement, CppCommonBlock,
    CppExternBlock)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppArrayType,
    CppTemplateType, CppNamedType, KIND_COMMON_REF)
from src.cpp_ir.expressions import CppBinaryOp, CppVariableRef, CppLiteral, CppF2CCommonBind
from src.abi.mangle import safe_ident as _safe_ident
from src.abi.types import type_to_string
from src.type_mapping import common_ref_type_name


class CommonDataInitPass(Pass):
    """Inject COMMON DATA initialization into main().

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (ctx._cpp_units modified in-place)
    """

    name = "common-data-init"
    description = "Post-lowering COMMON DATA injection into main()"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"_common_data_init", "_cpp_units", "common_blocks_ir"}
    produces: Set[str] = {"_cpp_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        common_data = ctx._common_data_init
        if not common_data:
            return PassResult.success(input_data)

        cpp_units: List[CppTranslationUnit] = ctx._cpp_units or []
        if not cpp_units:
            return PassResult.success(input_data)

        common_blocks_ir = ctx.common_blocks_ir or []

        fc = ctx.fortran_compiler
        for tu in cpp_units:
            for block in tu.extern_c_blocks:
                for func in block.functions:
                    if func.is_program:
                        self._inject_common_data(func, common_data,
                                                 common_blocks_ir, fc,
                                                 int_width=ctx.int_width)
                        break

        return PassResult.success(input_data)

    def _inject_common_data(self, func: CppFunction,
                            common_data: dict,
                            common_blocks_ir: list,
                            fortran_compiler: str = "gfortran",
                            int_width: int = 4) -> None:
        """Inject COMMON DATA declarations and init into main body.

        When multiple subprograms declare DATA for the same COMMON variable,
        the effective value is compiler-dependent:
          gfortran → first DATA wins when every statement initializes only
                     COMMON variables (BLOCK DATA style); otherwise the last
                     DATA statement wins
          ifort    → last  DATA wins
        """
        body = func.body
        prelude, common_data_names = self._build_data_prelude(
            common_data, fortran_compiler)
        if not common_data_names:
            return

        # Find which COMMON blocks reference these variables
        # Check BOTH body and early_decls for existing declarations/bindings
        # (lowering may have moved COMMON bindings to early_decls).
        _all_stmts = list(body) + list(func.early_decls)
        existing_names = {
            s.name.lower() for s in _all_stmts if isinstance(s, CppVarDecl)
        }
        data_common_body = self._emit_common_data_decls(
            common_blocks_ir, common_data_names, existing_names,
            _all_stmts, int_width)
        self._inject_common_prelude(body, data_common_body, prelude)

    @staticmethod
    def _build_data_prelude(common_data, fortran_compiler) -> tuple:
        """Build the DATA-init prelude and the set of COMMON data names."""
        prelude: List[CppStatement] = []
        common_data_names: set = set()
        for vname, val_list in common_data.items():
            if not val_list:
                continue
            # Each entry is a (value, mixed) tuple; "mixed" marks DATA
            # statements that also initialized local (non-COMMON) variables.
            if fortran_compiler == "gfortran":
                pick_idx = 0 if all(not m for _, m in val_list) else -1
            else:
                pick_idx = -1
            val_str = val_list[pick_idx][0] \
                if pick_idx < len(val_list) else val_list[-1][0]
            prelude.append(CppExprStmt(expr_obj=CppBinaryOp(
                left=CppVariableRef(name=vname),
                op=" = ",
                right=CppLiteral(value=val_str))))
            common_data_names.add(vname.lower())
        return prelude, common_data_names

    @staticmethod
    def _emit_common_data_decls(common_blocks_ir, common_data_names,
                                existing_names, all_stmts, int_width) -> list:
        """Emit declarations/bindings for COMMON members referenced by DATA."""
        data_common_body: List[CppStatement] = []
        for cb in common_blocks_ir:
            if not (hasattr(cb, 'members') and hasattr(cb, 'cpp_name')):
                continue
            cb_names = {m.name.lower() for m in cb.members
                        if hasattr(m, 'name') and m.name}
            if not (cb_names & common_data_names):
                continue
            data_common_body.extend(CommonDataInitPass._common_member_decls(
                cb, common_data_names, existing_names, int_width))
            data_common_body.extend(CommonDataInitPass._common_binding_stmt(
                cb, common_data_names, all_stmts))
        return data_common_body

    @staticmethod
    def _common_member_decls(cb, common_data_names, existing_names,
                             int_width) -> list:
        """Declarations for COMMON members referenced by DATA (missing ones)."""
        decls = []
        for m in cb.members:
            mn = _safe_ident(m.name.lower())
            if mn not in common_data_names or mn in existing_names:
                continue
            if m.is_array and m.array_extents:
                elem = m.type or CppFundamentalType("f2c_integer", int_width)
                decls.append(CppVarDecl(
                    name=mn,
                    type=CppArrayType(element_type=elem,
                                     extents=list(m.array_extents))))
            else:
                # Structural: only fundamental / template / named types have
                # a renderable scalar name.
                mt_name = (type_to_string(m.type)
                           if isinstance(
                               m.type,
                               (CppFundamentalType, CppTemplateType,
                                CppNamedType))
                           else "f2c_integer")
                decls.append(CppVarDecl(
                    name=mn,
                    type=CppTemplateType(kind=KIND_COMMON_REF,
                                         name=common_ref_type_name(mt_name)),
                    init="{}"))
        return decls

    @staticmethod
    def _common_binding_stmt(cb, common_data_names, all_stmts) -> list:
        """Emit a single F2C_COMMON binding when one does not already exist.

        Iterate cb.members list (NOT the set) to preserve declaration order
        from the original Fortran COMMON.
        """
        bind_names = [m.name.lower() for m in cb.members
                      if hasattr(m, 'name') and m.name
                      and m.name.lower() in common_data_names]
        if not bind_names:
            return []
        existing_binding = any(
            isinstance(s, CppExprStmt)
            and isinstance(s.expr_obj, CppF2CCommonBind)
            and s.expr_obj.block_name.rstrip('_') == cb.cpp_name.rstrip('_')
            for s in all_stmts)
        if existing_binding:
            return []
        return [CppExprStmt(expr_obj=CppF2CCommonBind(
            block_name=cb.cpp_name, members=list(bind_names)))]

    @staticmethod
    def _inject_common_prelude(body, data_common_body, prelude) -> None:
        """Prepend COMMON decls, then inject the DATA init after bindings."""
        if data_common_body:
            body[:] = data_common_body + body
        # Inject DATA init right after the F2C_COMMON bindings.
        split_idx = 0
        for i, s in enumerate(body):
            if isinstance(s, CppExprStmt) \
                    and isinstance(s.expr_obj, CppF2CCommonBind):
                split_idx = i + 1
        if split_idx > 0:
            body[split_idx:split_idx] = prelude
        else:
            body[:0] = prelude
