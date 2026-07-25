"""
Cray pointer fixup pass (CppIR post-processing).

After lowering, scans CppIR function bodies for Cray pointer patterns
and applies fixups:

1. LOC-based pointers: p = f2c::loc(buf) → p = reinterpret_cast<f2c_i8>(buf.data())
   plus pointee view construction (f2c::arr<...> over the LOC target).
2. Malloc-based pointers: inserts fixup that redirects the Cray pointer
   to the pointee's data address.

This runs AFTER LowerToCppIRPass but BEFORE emission.
"""

from __future__ import annotations
import re
from typing import List

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import (CppTranslationUnit, CppFunction,
    CppVarDecl, CppExprStmt, CppStatement)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppArrayType)
from src.cpp_ir.expressions import CppReinterpretCast, CppDataRef, CppVariableRef, CppBinaryOp, CppTemplateInstantiation, CppLiteral
from src.abi.mangle import safe_ident as _safe_ident


class CrayPointerFixupPass(Pass):
    """Apply Cray pointer fixups to generated CppIR.

    Input:  parse_result dict (reads ctx._cpp_units)
    Output: same (ctx._cpp_units modified in-place)
    """

    name = "cray-pointer-fixup"
    description = "Post-lowering Cray pointer body fixups"
    input_type = dict
    output_type = dict

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units: List[CppTranslationUnit] = getattr(ctx, '_cpp_units', []) or []
        if not cpp_units:
            return PassResult.success(input_data)

        gs = getattr(ctx, 'global_symbols', {}) or {}
        # Find all Cray pointee→pointer pairs
        cray_entries = [(name, sym.cray_pointer_name)
                        for name, sym in gs.items()
                        if sym.is_cray_pointee and sym.cray_pointer_name]
        if not cray_entries:
            return PassResult.success(input_data)

        for tu in cpp_units:
            for block in tu.extern_c_blocks:
                for func in block.functions:
                    self._fixup_function_body(func.body, cray_entries)

        return PassResult.success(input_data)

    def _fixup_function_body(self, body: List[CppStatement],
                             cray_entries: list):
        """Apply Cray pointer fixups to a single function body."""
        if not body:
            return

        # Phase 1: collect loc_targets (ptr_name → target_name)
        loc_targets: dict = {}
        for s in body:
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                rendered = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                m = re.match(r'(\w+)\s*=\s*f2c::loc\s*\((\w+)\)', rendered)
                if m:
                    loc_targets[m.group(1).lower()] = m.group(2).lower()

        for pointee_name, ptr_name in cray_entries:
            safe_ptr = _safe_ident(ptr_name)
            safe_pointee = _safe_ident(pointee_name)

            if ptr_name.lower() in loc_targets:
                self._fixup_loc_pointer(body, safe_ptr, safe_pointee,
                                        ptr_name, loc_targets)
            else:
                self._fixup_malloc_pointer(body, safe_ptr, safe_pointee)

    def _fixup_loc_pointer(self, body: list, safe_ptr: str, safe_pointee: str,
                           ptr_name: str, loc_targets: dict):
        """Fixup a Cray pointer assigned via f2c::loc()."""
        loc_target = loc_targets[ptr_name.lower()]
        safe_target = _safe_ident(loc_target)

        # Find the pointee declaration
        pointee_decl = next((s for s in body
            if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower()), None)
        if not pointee_decl:
            return

        # Determine element type and extent
        if isinstance(pointee_decl.type, CppArrayType):
            elem_t = pointee_decl.type.element_type
            extent = pointee_decl.type.extents[0] if pointee_decl.type.extents else "1"
        else:
            elem_t = CppFundamentalType("f2c_integer", 4)
            extent = "1"

        from src.cpp_ir.emitter import emit_type
        elem_name = emit_type(elem_t)

        # Remove owning declaration
        body[:] = [s for s in body if s is not pointee_decl]

        # Rewrite LOC: ptest = f2c::loc(buf) → reinterpret_cast
        for s in body:
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                txt = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                m = re.match(r'(\w+)\s*=\s*f2c::loc\((\w+)\)', txt)
                if m and m.group(1).lower() == ptr_name.lower():
                    s.expr_obj = CppBinaryOp(
                        left=CppVariableRef(name=safe_ptr),
                        op=" = ",
                        right=CppReinterpretCast(
                            target_type="f2c_i8",
                            inner=CppDataRef(inner=CppVariableRef(name=safe_target))))

        # Insert view declaration after the LOC rewrite
        view_decl = CppVarDecl(
            name=safe_pointee,
            type=CppFundamentalType("auto", 0),
            init_expr=CppTemplateInstantiation(
                template_name="f2c::arr",
                template_args=[elem_name, "1"],
                ctor_args=[
                    CppReinterpretCast(
                        target_type=f"{elem_name}*",
                        inner=CppReinterpretCast(
                            target_type="std::intptr_t",
                            inner=CppVariableRef(name=safe_ptr))),
                    CppTemplateInstantiation(
                        template_name="std::array",
                        template_args=["int", "1"],
                        ctor_args=[CppLiteral(value=extent)])
                ]))
        loc_pos = -1
        for i, s in enumerate(body):
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                rendered = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                if isinstance(rendered, str) and rendered.startswith(
                        f"{safe_ptr} = reinterpret_cast<f2c_i8>({safe_target}.data())"):
                    loc_pos = i + 1
                    break
        body.insert(loc_pos if loc_pos > 0 else 0, view_decl)

    def _fixup_malloc_pointer(self, body: list, safe_ptr: str, safe_pointee: str):
        """Fixup a Cray pointer assigned via malloc/alloc."""
        pointee_decl = next((s for s in body
            if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower()), None)
        if not pointee_decl or pointee_decl.init:
            return

        fixup_stmt = CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=safe_ptr),
            op=" = ",
            right=CppReinterpretCast(
                target_type="f2c_i8",
                inner=CppDataRef(inner=CppVariableRef(name=safe_pointee)))))

        # Insert after malloc/alloc statement
        insert_pos = None
        for i in range(len(body) - 1, -1, -1):
            s = body[i]
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                text = s.expr_obj.render() if callable(s.expr_obj.render) else str(s.expr_obj)
                if text.startswith(f"{safe_ptr} = f2c::fortran_malloc") or \
                   text.startswith(f"{safe_ptr} = f2c::fortran_alloc"):
                    insert_pos = i + 1
                    break
        if insert_pos is not None:
            body.insert(insert_pos, fixup_stmt)
