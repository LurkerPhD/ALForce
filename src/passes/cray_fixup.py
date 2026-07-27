"""
Cray pointer fixup pass (CppIR post-processing).

After lowering, scans CppIR function bodies for Cray pointer patterns
and applies fixups:

1. LOC-based pointers: p = f2c::loc(target) → p = reinterpret_cast<f2c_i8>(...)
   - For array targets: uses target.data()
   - For scalar targets: uses &target
2. Pointee view: scalar pointees use a dereference through the pointer at each
   use site (not a static reference, to correctly track COMMON changes).
   Array pointees use f2c::arr<...> view as before.
3. Malloc-based pointers: inserts fixup that redirects the Cray pointer
   to the pointee's data address.

This runs AFTER LowerToCppIRPass but BEFORE emission.
"""

from __future__ import annotations
import re
from typing import List, Optional, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.nodes import (CppTranslationUnit, CppFunction,
    CppVarDecl, CppExprStmt, CppStatement, CppWriteStmt)
from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType
from src.cpp_ir.expressions import (
    CppReinterpretCast, CppStaticCast, CppDataRef, CppVariableRef,
    CppBinaryOp, CppUnaryOp, CppFunctionCall, CppArrayRef,
    CppTemplateInstantiation, CppLiteral, CppDeref,
    CppAddrOf, CppMemberAccess, CppExpression, CppLambdaExpr)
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
    requires: Set[str] = {"_cpp_units", "global_symbols"}
    produces: Set[str] = {"_cpp_units"}

    def __init__(self):
        super().__init__()
        self._gs: dict = {}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        cpp_units: List[CppTranslationUnit] = ctx._cpp_units or []
        if not cpp_units:
            return PassResult.success(input_data)

        self._gs = ctx.global_symbols or {}
        # Find all Cray pointee→pointer pairs
        cray_entries = [(name, sym.cray_pointer_name)
                        for name, sym in self._gs.items()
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

        ptr_to_pointee = {pn: n for n, pn in cray_entries}

        # Phase 1a: handle primary pointer fixups
        for pointee_name, ptr_name in cray_entries:
            safe_ptr = _safe_ident(ptr_name)
            safe_pointee = _safe_ident(pointee_name)

            if ptr_name.lower() in loc_targets:
                self._fixup_loc_pointer(body, safe_ptr, safe_pointee,
                                        ptr_name, loc_targets)
            else:
                self._fixup_malloc_pointer(body, safe_ptr, safe_pointee)

        # Phase 1b: for array pointees with LOC, also insert set_ptr after
        # the malloc statement (if any) BEFORE the first LOC. This handles
        # the pattern: ptr1 = malloc(...); ... ; ptr1 = loc(b) where the
        # pointee is used between malloc and the first LOC.
        for pointee_name, ptr_name in cray_entries:
            if not self._is_scalar_pointee(pointee_name) and ptr_name.lower() in loc_targets:
                safe_ptr = _safe_ident(ptr_name)
                safe_pointee = _safe_ident(pointee_name)
                self._fixup_malloc_pointer(body, safe_ptr, safe_pointee)

        # Phase 2: add set_ptr calls after every cray pointer assignment.
        # Handles both:
        #   - LOCs with complex args (loc(b(2,2))) — not matched by Phase 1
        #   - Non-LOC pointer reassignments (ib = ia + 2*sizeof(i))
        for i in range(len(body) - 1, -1, -1):
            s = body[i]
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                rendered = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                # Match: ptr_name = <expr>  (any assignment to a cray pointer)
                m = re.match(r'(\w+)\s*=\s*(.*\S)', rendered)
                if m:
                    pn = m.group(1).lower()
                    if pn in ptr_to_pointee:
                        ptee_name = ptr_to_pointee[pn]
                        if not self._is_scalar_pointee(ptee_name):
                            # Check if the NEXT statement is already a set_ptr
                            # for this pointee — skip if so (avoids double-insert).
                            if (i + 1 < len(body)) and isinstance(body[i + 1], CppExprStmt):
                                next_rendered = (body[i + 1].expr_obj.render()
                                                 if callable(body[i + 1].expr_obj.render) else "")
                                if _safe_ident(ptee_name) in next_rendered and "set_ptr" in next_rendered:
                                    continue
                            set_ptr_stmt = self._build_pointee_set_ptr(
                                ptee_name, _safe_ident(pn))
                            if set_ptr_stmt:
                                body.insert(i + 1, set_ptr_stmt)

    def _is_scalar_pointee(self, pointee_name: str) -> bool:
        """Check if a Cray pointee is a scalar (no real array dimensions).
        
        Pointees whose cpp_type is already CppArrayType are always arrays,
        even if dimensions are placeholders (assumed-size or symbolic dims).
        """
        sym = self._gs.get(pointee_name.lower())
        if not sym:
            return True  # Unknown → treat as scalar for safety
        # Pointees with CppArrayType cpp_type are always arrays (handled by
        # DeclResolutionPass which wraps them based on explicit dimensions).
        if isinstance(getattr(sym, 'cpp_type', None), CppArrayType):
            return False
        # Pointees are scalar if they have no explicit array dimensions
        if not getattr(sym, 'dimensions', None):
            return True
        for d in sym.dimensions:
            if d.upper is not None and d.upper > 0:
                return False
        return True  # Only placeholder dimensions → scalar

    def _is_target_array(self, target_name: str) -> bool:
        """Check if a LOC target is an array type (has .data())."""
        sym = self._gs.get(target_name.lower())
        if not sym:
            return False
        # Array: either is_array+dimensions, or cpp_type is CppArrayType
        if getattr(sym, 'cpp_type', None) and isinstance(sym.cpp_type, CppArrayType):
            return True
        if getattr(sym, 'is_array', False) and getattr(sym, 'dimensions', None):
            for d in sym.dimensions:
                if d.upper is not None and d.upper > 0:
                    return True
        return False

    def _build_scalar_deref_expr(self, safe_ptr: str,
                                  pointee_type: Optional[str] = None) -> CppExpression:
        """Build *reinterpret_cast<T*>(static_cast<f2c_ptr_int>(p)).
        
        Uses the pointee's actual type (from global_symbols) for the
        reinterpret_cast target, so e.g. f2c_real pointees produce
        f2c_real* dereferences, not hardcoded f2c_integer*.
        
        For Cray pointers in COMMON (common_ref), static_cast is needed
        to invoke the user-defined conversion operator, then reinterpret_cast
        to convert the pointer-sized integer to a typed pointer.
        """
        elem_name = pointee_type or "f2c_integer"
        return CppDeref(
            inner=CppReinterpretCast(
                target_type=f"{elem_name}*",
                inner=CppStaticCast(
                    target_type="f2c_ptr_int",
                    inner=CppVariableRef(name=safe_ptr))))

    def _get_pointee_type_name(self, pointee_name: str) -> Optional[str]:
        """Get the C++ element type name for a pointee variable.
        
        Returns the type name used for reinterpret_cast in the dereference
        expression (e.g. 'f2c_integer', 'f2c_real', 'char').
        """
        from src.cpp_ir.cpp_types import CppStringType
        sym = self._gs.get(pointee_name.lower())
        if not sym or not sym.cpp_type:
            return None
        ct = sym.cpp_type
        if isinstance(ct, CppArrayType):
            ct = ct.element_type
        # CppStringType has .length but not .name
        if isinstance(ct, CppStringType):
            return "char"
        if hasattr(ct, 'name') and ct.name:
            return ct.name
        return "f2c_integer"

    def _resolve_symbolic_dim(self, dim_expr: str) -> Optional[str]:
        """Resolve a symbolic dimension expression (e.g. a PARAMETER name)
        to its numeric value from the symbol table.
        
        For example, maxproc=512 is stored as a PARAMETER in global_symbols.
        """
        if not dim_expr:
            return None
        sym = self._gs.get(dim_expr.lower())
        if sym and sym.is_parameter and sym.init_value is not None:
            iv = sym.init_value
            if isinstance(iv, (int, str)):
                return str(iv)
        return None

    def _build_pointee_set_ptr(self, pointee_name: str,
                                safe_ptr: str) -> Optional[CppExprStmt]:
        """Build a.set_ptr(reinterpret_cast<T*>(ptr1), {dims}) expression."""
        from src.abi.types import type_to_string as _type_to_str
        sym = self._gs.get(pointee_name.lower())
        if not sym:
            return None
        if self._is_scalar_pointee(pointee_name):
            return None  # Scalar pointees use dereference, not set_ptr

        # Compute proper element type name for the reinterpret_cast target.
        # Unlike _get_pointee_type_name (which returns "char" for CppStringType
        # for scalar deref), we need the full C++ type like "f2c::fstring<N>"
        # so set_ptr's T* matches the array element type.
        pointee_type = getattr(sym, 'cpp_type', None)
        if isinstance(pointee_type, CppArrayType):
            elem_type = pointee_type.element_type
        else:
            elem_type = pointee_type
        if elem_type is not None:
            elem_name = _type_to_str(elem_type)
        else:
            elem_name = "f2c_integer"
        if isinstance(pointee_type, CppArrayType) and pointee_type.extents:
            raw_extents = pointee_type.extents
        else:
            raw_extents = ["0"]

        # Try to resolve symbolic extents using HirDim.dim_expr
        hdims = getattr(sym, 'dimensions', None)
        extents = []
        for i, e in enumerate(raw_extents):
            if e == "0" and hdims and i < len(hdims):
                de = getattr(hdims[i], 'dim_expr', '')
                if de:
                    resolved = self._resolve_symbolic_dim(de)
                    if resolved:
                        extents.append(resolved)
                        continue
            extents.append(e)

        # Build pointer expression:
        # reinterpret_cast<T*>(static_cast<std::intptr_t>(ptr1))
        ptr_expr = CppReinterpretCast(
            target_type=f"{elem_name}*",
            inner=CppStaticCast(
                target_type="std::intptr_t",
                inner=CppVariableRef(name=safe_ptr)))

        # Build dims expression: std::array<int, N>{ext0, ext1, ...}
        dim_expr = CppTemplateInstantiation(
            template_name="std::array",
            template_args=["int", str(len(extents))],
            ctor_args=[CppLiteral(value=e) for e in extents])

        # Build: a.set_ptr(ptr_expr, dim_expr)
        safe_pointee = _safe_ident(pointee_name)
        return CppExprStmt(expr_obj=CppFunctionCall(
            name=f"{safe_pointee}.set_ptr",
            args=[ptr_expr, dim_expr]))

    def _replace_pointee_refs_in_body(self, body: list,
                                       pointee_name: str, safe_ptr: str):
        """Replace all CppVariableRef for the pointee with a dereference expr.
        
        For scalar pointees, every reference to the pointee variable is replaced
        with a dereference through the Cray pointer. This ensures the value is
        re-read from the pointer at each use, correctly tracking COMMON updates.
        """
        safe_pointee = _safe_ident(pointee_name)
        pointee_lower = pointee_name.lower() if pointee_name else ""
        pointee_type = self._get_pointee_type_name(pointee_name)

        for i, s in enumerate(body):
            if isinstance(s, CppVarDecl) and s.name.lower() == pointee_lower:
                # Keep declaration but change init to read through pointer
                deref_expr = self._build_scalar_deref_expr(safe_ptr, pointee_type)
                s.init = None
                s.init_expr = deref_expr
            elif isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                s.expr_obj = self._replace_var_ref(s.expr_obj, pointee_lower, safe_ptr,
                                                    pointee_type)
            elif isinstance(s, CppWriteStmt):
                new_items = []
                for item in s.items:
                    new_items.append(
                        self._replace_var_ref(item, pointee_lower, safe_ptr, pointee_type))
                s.items = new_items
            elif isinstance(s, CppVarDecl):
                if hasattr(s, 'init_expr') and s.init_expr:
                    s.init_expr = self._replace_var_ref(s.init_expr, pointee_lower,
                                                        safe_ptr, pointee_type)

    def _replace_var_ref(self, expr: CppExpression,
                         pointee_lower: str, safe_ptr: str,
                         pointee_type: Optional[str] = None) -> CppExpression:
        """Recursively replace CppVariableRef for pointee with dereference."""
        if expr is None:
            return None

        if isinstance(expr, CppVariableRef):
            if expr.name.lower() == pointee_lower:
                return self._build_scalar_deref_expr(safe_ptr, pointee_type)
            return expr

        # Walk children for known expression types
        if isinstance(expr, CppBinaryOp):
            expr.left = self._replace_var_ref(expr.left, pointee_lower, safe_ptr, pointee_type)
            expr.right = self._replace_var_ref(expr.right, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppReinterpretCast):
            expr.inner = self._replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppStaticCast):
            expr.inner = self._replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppDataRef):
            expr.inner = self._replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppDeref):
            expr.inner = self._replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppAddrOf):
            expr.inner = self._replace_var_ref(expr.inner, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppUnaryOp):
            expr.operand = self._replace_var_ref(expr.operand, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppFunctionCall):
            expr.args = [
                self._replace_var_ref(a, pointee_lower, safe_ptr, pointee_type) for a in expr.args]
        elif isinstance(expr, CppArrayRef):
            expr.indices = [
                self._replace_var_ref(i, pointee_lower, safe_ptr, pointee_type) for i in expr.indices]
        elif isinstance(expr, CppTemplateInstantiation):
            expr.ctor_args = [
                self._replace_var_ref(a, pointee_lower, safe_ptr, pointee_type) for a in expr.ctor_args]
        elif isinstance(expr, CppMemberAccess):
            expr.target = self._replace_var_ref(expr.target, pointee_lower, safe_ptr, pointee_type)
        elif isinstance(expr, CppLambdaExpr):
            if expr.body is not None:
                expr.body = self._replace_var_ref(expr.body, pointee_lower,
                                                   safe_ptr, pointee_type)

        return expr

    def _fixup_loc_pointer(self, body: list, safe_ptr: str, safe_pointee: str,
                           ptr_name: str, loc_targets: dict):
        """Fixup a Cray pointer assigned via f2c::loc()."""
        loc_target = loc_targets[ptr_name.lower()]
        safe_target = _safe_ident(loc_target)

        # Determine if pointee is scalar or array
        is_scalar = self._is_scalar_pointee(safe_pointee)
        target_is_array = self._is_target_array(loc_target)

        if is_scalar:
            # ── Scalar pointee ──
            # 1. Rewrite LOC: p = f2c::loc(target) → p = reinterpret_cast<f2c_i8>(&target)
            #    For array targets: reinterpret_cast<f2c_i8>(target.data())
            #    For scalar targets: reinterpret_cast<f2c_i8>(&target)
            for s in body:
                if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                    txt = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                    m = re.match(r'(\w+)\s*=\s*f2c::loc\((\w+)\)', txt)
                    if m and m.group(1).lower() == ptr_name.lower():
                        inner_expr = (CppDataRef(inner=CppVariableRef(name=safe_target))
                                      if target_is_array
                                      else CppAddrOf(inner=CppVariableRef(name=safe_target)))
                        s.expr_obj = CppBinaryOp(
                            left=CppVariableRef(name=safe_ptr),
                            op=" = ",
                            right=CppReinterpretCast(
                                target_type="f2c_i8",
                                inner=inner_expr))

            # 2. Replace pointee refs in body with dereference through pointer
            self._replace_pointee_refs_in_body(body, safe_pointee, safe_ptr)
            return

        # ── Array pointee ──
        # Keep the original f2c::arr<..., N> a; declaration in place.
        # After the LOC rewrite, insert a.set_ptr(reinterpret_cast<T*>(ptr1), dims)
        # to bind the array view to the new pointer location.

        # Rewrite LOC: p = f2c::loc(buf) → reinterpret_cast
        for s in body:
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                txt = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                m = re.match(r'(\w+)\s*=\s*f2c::loc\((\w+)\)', txt)
                if m and m.group(1).lower() == ptr_name.lower():
                    if target_is_array:
                        s.expr_obj = CppBinaryOp(
                            left=CppVariableRef(name=safe_ptr),
                            op=" = ",
                            right=CppReinterpretCast(
                                target_type="f2c_i8",
                                inner=CppDataRef(inner=CppVariableRef(name=safe_target))))
                    else:
                        s.expr_obj = CppBinaryOp(
                            left=CppVariableRef(name=safe_ptr),
                            op=" = ",
                            right=CppReinterpretCast(
                                target_type="f2c_i8",
                                inner=CppAddrOf(
                                    inner=CppVariableRef(name=safe_target))))

        # Insert set_ptr after the LOC rewrite so the view uses the new pointer
        set_ptr_stmt = self._build_pointee_set_ptr(safe_pointee, safe_ptr)
        if set_ptr_stmt:
            loc_pos = -1
            for i, s in enumerate(body):
                if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                    rendered = s.expr_obj.render() if callable(s.expr_obj.render) else ""
                    if isinstance(rendered, str) and (
                            rendered.startswith(
                                f"{safe_ptr} = reinterpret_cast<f2c_i8>({safe_target}.data())")
                            or rendered.startswith(
                                f"{safe_ptr} = reinterpret_cast<f2c_i8>(&{safe_target})")):
                        loc_pos = i + 1
                        break
            body.insert(loc_pos if loc_pos > 0 else 0, set_ptr_stmt)

    def _fixup_malloc_pointer(self, body: list, safe_ptr: str, safe_pointee: str):
        """Fixup a Cray pointer assigned via malloc/alloc."""
        pointee_decl = next((s for s in body
            if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower()), None)
        if not pointee_decl:
            return

        # For scalar pointees, replace references with derefs through the pointer.
        # This handles the case where the pointer is set externally (e.g., via COMMON
        # by a subroutine call) — every use of the pointee reads through the pointer.
        if self._is_scalar_pointee(safe_pointee):
            self._replace_pointee_refs_in_body(body, safe_pointee, safe_ptr)
            return

        # ── Array pointee ──
        # Keep the original f2c::arr<..., N> a; declaration in place.
        # Insert a.set_ptr(reinterpret_cast<T*>(ptr1), dims) after malloc/alloc.
        set_ptr_stmt = self._build_pointee_set_ptr(safe_pointee, safe_ptr)
        if not set_ptr_stmt:
            return

        # Insert after malloc/alloc statement, or at the pointee's
        # declaration position if no malloc is found (e.g. COMMON-based
        # Cray pointers where the pointer is set by another function).
        insert_pos = None
        pointee_pos = None
        for i in range(len(body) - 1, -1, -1):
            s = body[i]
            if isinstance(s, CppVarDecl) and s.name.lower() == safe_pointee.lower():
                pointee_pos = i + 1  # insert right after pointee decl
            if isinstance(s, CppExprStmt) and hasattr(s.expr_obj, 'render'):
                text = s.expr_obj.render() if callable(s.expr_obj.render) else str(s.expr_obj)
                if text.startswith(f"{safe_ptr} = f2c::fortran_malloc") or \
                   text.startswith(f"{safe_ptr} = f2c::fortran_alloc") or \
                   text.startswith(f"{safe_ptr} = f2c::malloc"):
                    insert_pos = i + 1
                    break

        # Determine equivalence-backed pointer info for better positioning.
        # When the pointer is an equivalence alias (e.g. dynworkoff0ptr is a
        # reference to xnstrnptrs(1)), set_ptr must be placed AFTER all
        # assignments to the equivalence primary so the pointer variable
        # holds a valid address.
        ptr_lower = safe_ptr.lower()
        equiv_alias_idx = None
        equiv_primary_name = None
        for j, s in enumerate(body):
            if isinstance(s, CppVarDecl) and s.name.lower() == ptr_lower:
                if isinstance(s.type, CppFundamentalType) and '&' in s.type.name:
                    equiv_alias_idx = j
                    if s.init_expr and hasattr(s.init_expr, 'render'):
                        try:
                            _rendered = s.init_expr.render() if callable(s.init_expr.render) else str(s.init_expr)
                            _m = re.search(r'reinterpret_cast<char\*>\s*\(\s*(\w+)\.data\(\)', _rendered)
                            if _m:
                                equiv_primary_name = _m.group(1).lower()
                        except Exception:
                            pass
                break

        if insert_pos is not None:
            target_pos = insert_pos
        elif equiv_alias_idx is not None:
            # Equivalence-backed: position AFTER all the primary's assignments
            # and the alias declaration itself.
            target_pos = equiv_alias_idx + 1
            if equiv_primary_name:
                _last_assign = target_pos
                for _j in range(target_pos, len(body)):
                    _s = body[_j]
                    if isinstance(_s, CppExprStmt) and hasattr(_s.expr_obj, 'render'):
                        _text = _s.expr_obj.render() if callable(_s.expr_obj.render) else str(_s.expr_obj)
                        _m2 = re.match(
                            rf'{re.escape(equiv_primary_name)}\s*\([^)]*\)\s*=\s*.+',
                            _text)
                        if _m2:
                            _last_assign = _j + 1
                target_pos = max(target_pos, _last_assign)
        else:
            target_pos = pointee_pos

        if target_pos is not None:
            body.insert(target_pos, set_ptr_stmt)
