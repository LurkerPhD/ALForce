"""
Fortran AST → C++ IR transformer.

Reads the Fortran AST (from ``parse.json``) and semantic analysis
results (from ``analyze.json``) and produces CppIR nodes ready for
the emitter.

This is designed for incremental implementation: individual node-type
handlers are added one at a time as the shadow-mode comparison drives
them.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Set, Any

from src.cpp_ir import (
    CppTranslationUnit, CppExternBlock,
    CppFunction, CppParam,
    CppStatement, CppCompound, CppVarDecl, CppExprStmt, CppReturn,
    CppFor, CppIf, CppGoto, CppLabel, CppSwitch, CppCase,
    CppIoStmt, CppGlobalVar, CppCommonBlock, CppCommonMember,
    CppDataInit, CppLambda, CppStructDef, CppStructMember,
    CppType, CppFundamentalType, CppArrayType, CppStringType,
    CppPointerType, CppNamedType,
    cpp_type_to_dict, cpp_type_from_dict,
)
from src.abi.mangle import safe_ident as _safe_ident

from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType, ArrayType, ScalarType
from src.cpp_ir.expressions import (
    CppExpression, CppLiteral, CppVariableRef, CppVoidPtrRef,
    CppF2CArg, CppBinaryOp, CppUnaryOp, CppFunctionCall,
    CppF2CAbiCall, CppArrayRef, CppVoidPtrCast, CppStringLiteral,
    CppRawExpr,
)
from src.symbol_table import SymbolTable



def _cpp_type_name(cpp_type) -> str:
    """Get the C++ type name from a CppType, handling all subtypes."""
    if cpp_type is None:
        return "f2c_integer"
    if hasattr(cpp_type, 'name') and cpp_type.name:
        return cpp_type.name
    if hasattr(cpp_type, 'element_type'):
        return _cpp_type_name(cpp_type.element_type)
    if hasattr(cpp_type, 'length') and cpp_type.length:
        return f"f2c::fstring<{cpp_type.length}>"
    return "f2c_integer"


class FortranToCppTransformer:
    """Transform the Fortran AST into CppIR nodes.

    Usage::

        transformer = FortranToCppTransformer(config)
        tu = transformer.transform_file(file_info, analyze_result)
        cpp_text = emitter.emit_translation_unit(tu)
    """

    def __init__(self, config: dict = None, symtab: SymbolTable = None,
                 diagnostics: 'DiagnosticCollector' = None,
                 ctx: 'PassContext' = None):
        self.config = config or {}
        self.int_width = self.config.get("int_width", 4)
        self.real_width = self.config.get("real_width", 4)
        self.fortran_compiler = self.config.get("fortran_compiler", "gfortran")
        self._type_flags = TypeMappingFlags(
            int_width=self.int_width,
            real_width=self.real_width,
        )
        self.symtab = symtab or SymbolTable(type_flags=self._type_flags)
        if diagnostics is None:
            from src.diagnostics import DiagnosticCollector
            diagnostics = DiagnosticCollector()
        self.diagnostics = diagnostics
        # PassContext from the HIR pipeline (may be None for backward compat)
        self.ctx = ctx
        self._func_def_file: Dict[str, str] = {}
        self._func_param_count: Dict[str, int] = {}  # func_name → number of formal params
        self._call_graph: List[dict] = []
        self._common_blocks: List[dict] = []
        self._format_labels: Dict[int, str] = {}
        self._module_proc_map: dict[str, str] = {}
        self._local_common_blocks: List[CppCommonBlock] = []
        self._emitted_labels = set()
        self._pending_global_decls: List[CppGlobalVar] = []
        self._assumed_char_params: Dict[str, List[int]] = {}  # func_name → param indexes with character*(*)
        self._cat_counter: int = 0  # counter for unnamed temporaries (concatenation results)
        self._contained_lambda_names: Set[str] = set()  # names of subprograms emitted as lambdas in current scope
        self._elemental_funcs: Set[str] = set()  # names of ELEMENTAL functions
        self._call_arg_counts: Dict[str, int] = {}  # callee → max actual args seen at call sites
        self._file_id_to_header: Dict[str, str] = {}  # file_id → "header_basename.h"
        self._common_member_dims: Dict[str, list] = {}  # var_name_low → dimension list for COMMON array members
        self._current_func_name: str = ""  # name of the function being transformed (empty = sub/program)

    def _reset_unit_state(self):
        """Reset per-unit state before transforming a new unit."""
        self._emitted_labels = set()
        self._local_common_blocks = []
        self._local_common_blocks = []

    def _collect_call_arg_counts(self, units: list):
        """Scan all units for CALL statements to track max actual args per callee.
        
        When a subroutine is called with more arguments than formal parameters,
        the function definition must be padded with extra void* params so the
        C++ call sites compile (Fortran ignores extras at the ABI level).
        """
        for unit in units:
            body = unit.get("body", [])
            self._count_call_args(body, self._call_arg_counts)
            # Also scan contained subprograms
            for sub in unit.get("contains", []):
                self._count_call_args(sub.get("body", []), self._call_arg_counts)

    @staticmethod
    def _count_call_args(body: list, result: dict):
        """Recursively count max actual arguments at each CALL site."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Call":
                callee = stmt.get("name", "").lower()
                nargs = len(stmt.get("args", []))
                if callee and (callee not in result or nargs > result[callee]):
                    result[callee] = nargs
            # Recurse into nested bodies
            for val in stmt.values():
                if isinstance(val, list):
                    FortranToCppTransformer._count_call_args(val, result)
                elif isinstance(val, dict) and "body" in val:
                    body2 = val["body"]
                    FortranToCppTransformer._count_call_args(
                        body2 if isinstance(body2, list) else [], result)

    def _pad_params_to_max_call(self, name: str, params: List[CppParam]) -> List[CppParam]:
        """Pad function params with extra void* up to max call-site arity."""
        name_low = name.lower()
        max_count = self._call_arg_counts.get(name_low, len(params))
        if max_count <= len(params):
            return params
        result = list(params)
        for i in range(len(params) + 1, max_count + 1):
            result.append(CppParam(
                name=f"_p_extra_{i}",
                type=CppFundamentalType("void", 0),
                is_void_ptr=True,
            ))
        return result

    def _build_assumed_char_cache(self, units: list):
        """Scan units for character*(*) parameters (assumed-length character).
        
        Populates self._assumed_char_params with {func_name: [param_indexes...]}.
        Used by _transform_call to generate correct argument calling sequences.
        """
        for unit in units:
            utype = unit.get("__type__", "")
            uname = unit.get("name", "").lower()
            if utype not in ("Subroutine", "Function"):
                continue
            params = unit.get("params", [])
            if not params:
                continue
            assumed_indexes: List[int] = []
            # Build map of param_name → param_index
            param_index = {}
            for pi, p in enumerate(params):
                pname = p.get("name", "") if isinstance(p, dict) else str(p)
                if pname:
                    param_index[pname.lower()] = pi
            # Check body declarations for character*(*)
            body = unit.get("body", [])
            for stmt in body:
                if not (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"):
                    continue
                var_type = stmt.get("var_type", "")
                if var_type == "PARAMETER":
                    continue
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "")
                    char_len = vi.get("char_len", 0)
                    if char_len == -1 and vname.lower() in param_index:
                        assumed_indexes.append(param_index[vname.lower()])
            if assumed_indexes:
                self._assumed_char_params[uname] = sorted(set(assumed_indexes))

    # ═══════════════════════════════════════════════════════════════
    # File-level entry point
    # ═══════════════════════════════════════════════════════════════

    def transform_file(self, file_info: dict,
                       analyze_result: dict = None) -> Optional[CppTranslationUnit]:
        """Transform a single parsed file into a CppTranslationUnit.

        Three-phase architecture:
          Phase 1 — Scan:   collect types, symbols, COMMON blocks, labels
          Phase 2 — Build:  Fortran AST → CppIR nodes
          Phase 3 — Fixup:  ENTRY parameter mapping, label resolution,
                            cross-file references, COMMON injection

        Returns ``None`` if the file can't be handled.
        """
        # ── Phase 0: Setup ──────────────────────────────────────
        if file_info.get("status") != "ok":
            return None

        source_path = file_info.get("source_path", "")
        base = self._basename(source_path)
        file_id = file_info.get("id", "")
        self._current_file_id = file_id
        self._cat_counter = 0
        units = file_info.get("units", [])

        # ── Phase 1: Scan — cross-file info, includes, types ────
        # Load cross-file data from analyze_result
        self._load_analyze(analyze_result)
        if analyze_result:
            self.symtab = SymbolTable(analyze_result, type_flags=self._type_flags)

        # Build cache of character*(*) parameters for all units (used by call sites)
        self._build_assumed_char_cache(units)

        # Also scan other files in the analyze result for cross-file calls
        if analyze_result:
            for other_finfo in analyze_result.get("files", []):
                if other_finfo.get("id") != file_id:
                    self._build_assumed_char_cache(other_finfo.get("units", []))

        # Collect max actual argument counts at all call sites (for padding
        # function definitions with extra void* params when caller passes
        # more arguments than the formal parameter list).
        self._collect_call_arg_counts(units)
        if analyze_result:
            for other_finfo in analyze_result.get("files", []):
                if other_finfo.get("id") != file_id:
                    self._collect_call_arg_counts(other_finfo.get("units", []))

        includes = []
        extern_blocks = []
        global_vars = []
        common_refs = []
        forward_decls = []

        # Add cross-file includes for functions called but defined elsewhere
        for unit in units:
            self._add_cross_file_includes(unit, includes, forward_decls)

        # BlockData: generate constructor for DATA initialization
        blockdata_units = [u for u in units if u.get("__type__") == "BlockData"]
        blockdata_constructors = []

        for unit in units:
            try:
                unit_type = unit.get("__type__", "")
                if unit_type == "Module":
                    # Transform module-contained subprograms with module prefix
                    module_name = unit.get("name", "").lower()
                    for c in unit.get("contains", []):
                        c_type = c.get("__type__", "")
                        if c_type in ("Subroutine", "Function"):
                            c_func = self._transform_unit(c, source_path)
                            if c_func is not None:
                                # Wrap in module-qualified name
                                c_func.name = f"F2C_ABI_MODULE({module_name}, {c.get('name', '').lower()})"
                                extern_blocks.append(CppExternBlock(functions=[c_func]))
                    continue
                if unit_type in ("Program", "Subroutine", "Function", "BlockData"):
                    if unit_type == "Subroutine" and unit.get("entries"):
                        funcs = self._transform_subroutine_with_entries(unit)
                        if funcs:
                            extern_blocks.append(CppExternBlock(functions=funcs))
                    else:
                        # Pass contained subprograms to be emitted as lambdas inside parent
                        contained = unit.get("contains", [])
                        func = self._transform_unit(unit, source_path, contained_subs=contained)
                        if func is not None:
                            extern_blocks.append(CppExternBlock(functions=[func]))
                    # Contained subprograms are now handled as lambdas inside their parent --
                    # do NOT emit them as separate extern "C" functions.
                    continue
            except Exception as exc:
                # Any failure in unit transform → record and skip
                import sys, traceback
                msg = f"[NEWCG] unit transform FAILED ({unit.get('__type__','?')} {unit.get('name','?')}): {exc}"
                self.diagnostics.error("E030", msg, SourceLocation(file=source_path))
                traceback.print_exc(file=sys.stderr)
                return None

        # ── Phase 3: Fixup — ENTRY globals, PARAMETER consts, COMMON refs ──
        if not extern_blocks and not blockdata_constructors and not struct_defs and not self._pending_global_decls:
            return None

        # Add pending global decls (e.g. ENTRY shared static variables)
        global_vars.extend(self._pending_global_decls)
        self._pending_global_decls = []

        # Collect file-scope PARAMETER constants AFTER unit transforms (when
        # symtab has full type info), so f2c::arr constructors in the emitter's
        # void* deref block can reference them.
        file_param_decls: List[CppGlobalVar] = []
        seen_params: set = set()
        for unit in units:
            for stmt in unit.get('body', []):
                if not (isinstance(stmt, dict) and stmt.get('__type__') == 'Declaration'):
                    continue
                if stmt.get('var_type') != 'PARAMETER':
                    continue
                for vi in stmt.get('variables', []):
                    vname = vi.get('name', '').lower()
                    if vname in seen_params:
                        continue
                    seen_params.add(vname)
                    init_val = vi.get('initial_value', None)
                    if init_val is None:
                        continue
                    init_str = None
                    e = self._transform_expr(init_val)
                    if e is not None:
                        init_str = e.render()
                    elif isinstance(init_val, dict):
                        init_str = self._expr_str(init_val)
                    if init_str:
                        # Look up type from symtab, falling back to _collect_declared_types
                        # (symtab may have exited unit scope by now, so type might be None).
                        sym = self.symtab.lookup(vname)
                        if sym and sym.cpp_type:
                            cpp_type = sym.cpp_type
                        else:
                            # Re-derive type from the preceding declaration
                            for u2 in units:
                                for s2 in u2.get('body', []):
                                    if not (isinstance(s2, dict) and s2.get('__type__') == 'Declaration'):
                                        continue
                                    if s2.get('var_type') in ('PARAMETER', 'COMMON', 'SAVE', 'IMPLICIT'):
                                        continue
                                    for vi2 in s2.get('variables', []):
                                        if vi2.get('name', '').lower() == vname:
                                            ft_dict = vi2.get('fortran_type') or s2.get('fortran_type')
                                            if ft_dict and isinstance(ft_dict, dict):
                                                from src.ast_nodes import FortranType
                                                decl_ft = FortranType.from_dict(ft_dict)
                                                cpp_type = fortran_to_cpp_type(decl_ft, flags=self._type_flags)
                                            else:
                                                vt2 = s2.get('var_type', '')
                                                kind2 = s2.get('kind', 0)
                                                length2 = s2.get('length', 0)
                                                cl2 = vi2.get('char_len', 0)
                                                if cl2:
                                                    from src.cpp_ir.cpp_types import CppStringType
                                                    cpp_type = CppStringType(length=cl2)
                                                else:
                                                    cpp_type = CppFundamentalType('f2c_integer', self.int_width)
                                            break
                                    if cpp_type:
                                        break
                        if cpp_type is None:
                            cpp_type = CppFundamentalType('f2c_integer', self.int_width)
                        file_param_decls.append(CppGlobalVar(
                            name=_safe_ident(vname),
                            type=cpp_type,
                            is_static=True,
                            is_extern=False,
                            init=init_str,
                        ))
                        # Mark as parameter so body-level emission skips it
                        if sym:
                            sym.is_parameter = True
        global_vars.extend(file_param_decls)

        # Generate BlockData constructor functions
        for bd_unit in blockdata_units:
            bd_body = bd_unit.get("body", [])
            bd_data_inits = {}
            bd_common_name = ""
            bd_common_vars = []  # (name, type_str, dims) from COMMON declaration
            for s in bd_body:
                if not isinstance(s, dict):
                    continue
                if s.get("__type__") == "Declaration" and s.get("var_type") == "COMMON":
                    bd_common_name = s.get("common_name", "")
                    for vi in s.get("variables", []):
                        vname = vi.get("name", "").lower()
                        vtype = vi.get("type", "INTEGER")
                        vdims = vi.get("dimension", [])
                        vkind = vi.get("kind", 0)
                        if vkind:
                            kind_map = {"INTEGER": {1: "*1", 2: "*2", 4: "", 8: "*8"},
                                        "REAL": {4: "", 8: "*8", 16: "*16"}}
                            suffix = kind_map.get(vtype, {}).get(vkind, "")
                            vtype = f"{vtype}{suffix}" if suffix else vtype
                        bd_common_vars.append((vname, vtype, vdims))
                elif s.get("__type__") == "DataStmt":
                    self._collect_data_init(s, bd_data_inits)

            if bd_data_inits and bd_common_name:
                # Compute COMMON block byte offsets from variable declarations
                bd_offsets = {}
                offset = 0
                for vname, vtype, vdims in bd_common_vars:
                    elem_size = self._fort_type_size(vtype)
                    if vdims:
                        arr_size = 1
                        for d in vdims:
                            if isinstance(d, list):
                                lo, hi = d[0], d[-1]
                                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                                    arr_size *= (int(hi) - int(lo) + 1)
                            elif isinstance(d, (int, float)):
                                arr_size *= int(d)
                        var_size = arr_size * elem_size
                    else:
                        var_size = elem_size
                    bd_offsets[vname] = offset
                    offset += var_size

                init_stmts = []
                cb_sym = f"{bd_common_name}_"
                for var_name, init_val in bd_data_inits.items():
                    var_low = var_name.lower()
                    var_offset = bd_offsets.get(var_low, 0)
                    init_str = init_val.render() if hasattr(init_val, 'render') else str(init_val)
                    sym = self.symtab.lookup(var_low)
                    if sym and sym.cpp_type:
                        cpp_type_str = _cpp_type_name(sym.cpp_type)
                    else:
                        cpp_type_str = "f2c_integer"
                    init_stmts.append(
                        CppExprStmt(
                            expr=f"*reinterpret_cast<{cpp_type_str}*>({cb_sym} + {var_offset}) = {init_str}",
                            expr_obj=CppRawExpr(text=f"*reinterpret_cast<{cpp_type_str}*>({cb_sym} + {var_offset}) = {init_str}"),
                        )
                    )
                
                if init_stmts:
                    guard_var = f"_f2c_comdata_init"
                    constructor_body = [CppVarDecl(name=guard_var, type=CppFundamentalType("bool", 1), init="false", is_static=True)]
                    constructor_body.append(CppIf(cond_obj=CppRawExpr(text=f"!{guard_var}"), then_body=init_stmts))
                    constructor_body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{guard_var} = true")))
                    
                    bd_comment = f"BLOCK DATA initialization for COMMON blocks"
                    bd_func = CppFunction(
                        name="_f2c_blockdata_init",
                        return_type=CppFundamentalType("void", 0),
                        params=[],
                        body=constructor_body,
                        comment=bd_comment,
                        is_constructor=True,
                    )
                    blockdata_constructors.append(bd_func)

        # Pre-scan: check if any unit in this file declares COMMON blocks
        # (before transform populates _local_common_blocks).
        local_has_common = False
        for unit in units:
            for stmt in unit.get("body", []):
                if (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"
                        and stmt.get("var_type") == "COMMON"):
                    local_has_common = True
                    break

        # Add common_blocks.h include if this file uses COMMON blocks
        if self._file_uses_common(file_id) or local_has_common:
            includes.append('"common_blocks.h"')

        # Build COMMON block refs for this file (from analyze.json)
        if self._file_uses_common(file_id):
            for cb in self._common_blocks:
                files = cb.get("files", [])
                if file_id in files:
                    common_refs.append(self._build_common_block(cb, file_id))

        # Also add locally-detected COMMON blocks (from _scan_local_common)
        for cb in self._local_common_blocks:
            dup = False
            for c in common_refs:
                # Normalize: local blank COMMON name="" matches analyze _BLANK_
                c_name_norm = c.name.lower() if c.name else ""
                cb_name_norm = cb.name.lower() if cb.name else ""
                if c_name_norm == cb_name_norm or (c_name_norm == "_blank_" and cb_name_norm == ""):
                    # Replace member list, size, and cpp_name with local version (correct types, offsets, __BLNK__)
                    c.members = list(cb.members)
                    c.cpp_name = cb.cpp_name
                    c.size = cb.size
                    dup = True
                    break
            if not dup:
                common_refs.append(cb)

        hdr_name = f"{base}.h"

        # Collect derived type definitions (TYPE/STRUCTURE)
        struct_defs: List[CppStructDef] = []
        for unit in units:
            for stmt in unit.get("body", []):
                if not isinstance(stmt, dict):
                    continue
                tt = stmt.get("__type__", "")
                if tt == "TypeDeclaration":
                    sd = self._build_struct_def_from_type_decl(stmt)
                    if sd:
                        struct_defs.append(sd)
                elif tt == "StructureDeclaration":
                    sd = self._build_struct_def_from_struct_decl(stmt)
                    if sd:
                        struct_defs.append(sd)

        tu = CppTranslationUnit(
            source_path=source_path,
            header_name=hdr_name,
            compiler=self.fortran_compiler,
            includes=includes,
            extern_c_blocks=extern_blocks,
            global_vars=global_vars,
            common_blocks=common_refs,
            forward_decls=forward_decls,
            constructor_functions=blockdata_constructors,
            struct_defs=struct_defs,
        )
        return tu

    def _build_struct_def_from_type_decl(self, stmt: dict) -> Optional[CppStructDef]:
        """Convert a TypeDeclaration statement into a CppStructDef."""
        from src.cpp_ir.cpp_types import CppStringType
        name = stmt.get("name", "")
        if not name:
            return None
        members_raw = stmt.get("members", [])
        members = []
        for m in members_raw:
            if not isinstance(m, dict):
                continue
            mname = m.get("name", "")
            mtype_str = m.get("var_type", "INTEGER")
            mkind = m.get("kind", 0)
            mchar_len = m.get("char_len", 0)
            mdims = m.get("dimension", [])
            minit = m.get("initial_value", None)
            if mkind:
                kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                            "REAL": {4: "REAL*4", 8: "REAL*8", 16: "REAL*16"},
                            "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                            "COMPLEX": {4: "COMPLEX*8", 8: "COMPLEX*16", 16: "COMPLEX*32"}}
                mapped = kind_map.get(mtype_str, {}).get(mkind)
                if mapped:
                    mtype_str = mapped
            if mtype_str == "CHARACTER" and mchar_len > 0:
                cpp_type = CppStringType(length=mchar_len)
            elif mtype_str == "CHARACTER":
                cpp_type = CppFundamentalType("char", 1)
            else:
                from src.type_mapping import fortran_type_str_to_cpp
                cpp_type_str = fortran_type_str_to_cpp(mtype_str, flags=self._type_flags)
                cpp_type = CppFundamentalType(cpp_type_str, 4)
            arr_extents = []
            for d in mdims:
                if isinstance(d, list):
                    if len(d) >= 2:
                        lo, hi = d[0], d[1]
                        if isinstance(lo, int) and isinstance(hi, int):
                            arr_extents.append(str(hi - lo + 1))
                        elif isinstance(hi, int):
                            arr_extents.append(str(hi))
                        else:
                            arr_extents.append(str(hi))
                elif isinstance(d, int):
                    arr_extents.append(str(d))
            init_str = None
            if minit is not None:
                if isinstance(minit, dict) and minit.get("__type__") == "Literal":
                    init_str = self._expr_str(minit)
                else:
                    init_str = str(minit)
            members.append(CppStructMember(
                name=mname,
                type=cpp_type,
                array_extents=arr_extents,
                init=init_str,
            ))
        return CppStructDef(name=name, members=members) if members else None

    def _build_struct_def_from_struct_decl(self, stmt: dict) -> Optional[CppStructDef]:
        """Convert a StructureDeclaration into a CppStructDef (same logic)."""
        return self._build_struct_def_from_type_decl(stmt)

    def _file_uses_common(self, file_id: str) -> bool:
        """Check if a file references any COMMON blocks."""
        for cb in self._common_blocks:
            if file_id in cb.get("files", []):
                return True
        if self._local_common_blocks:
            return True
        return False


    def _is_common_in_local(self, cb_name: str) -> bool:
        """Check if a COMMON block is already handled by local detection."""
        name = cb_name.lower().rstrip('_')
        for cb in self._local_common_blocks:
            if cb.name.lower() == name or cb.cpp_name.lower() == cb_name.lower():
                return True
        return False
    def _build_common_block(self, cb: dict, file_id: str) -> CppCommonBlock:
        """Build a CppCommonBlock from analyze.json info."""
        name = cb.get("name", "")
        # Blank COMMON: map _BLANK_ to __BLNK__
        if name == "_BLANK_" or not name:
            name = ""
            cpp_name = "__BLNK__"
        else:
            cpp_name = cb.get("symbol_name", f"{name}_")
        max_size = cb.get("max_size", 0)

        # Find the member types from the file's declarations
        # For now, use type info from analyze.json (which has "" type for simple cases)
        members = []
        offset = 0
        for m in cb.get("members", []):
            mname = m.get("name", "")
            mtype_str = m.get("type", "")
            # Resolve type from the local unit declarations when empty
            cpp_type = CppFundamentalType("f2c_integer", self.int_width)
            if mtype_str:
                mtype_ft = FortranType.from_decl(mtype_str, kind=0, length=0)
                cpp_type = fortran_to_cpp_type(mtype_ft, flags=self._type_flags)
            members.append(CppCommonMember(
                name=mname,
                type=cpp_type,
                offset=offset,
            ))
            offset += cpp_type.size if hasattr(cpp_type, 'size') else self.int_width

        if not max_size and offset:
            max_size = offset

        return CppCommonBlock(
            name=name,
            cpp_name=cpp_name,
            size=max_size,
            members=members,
        )

    def _basename(self, path: str) -> str:
        """Return the stem (no dir, no ext) of a file path."""
        import os
        return os.path.splitext(os.path.basename(path))[0]

    def _load_analyze(self, analyze_result: dict, parse_result: dict = None):
        """Load cross-file information from semantic analysis.
        
        When PassContext (self.ctx) is available, prefers it over
        analyze_result for symbols and COMMON blocks."""
        # Prefer PassContext data when available
        if self.ctx is not None:
            if hasattr(self.ctx, 'common_blocks') and self.ctx.common_blocks:
                self._common_blocks = list(self.ctx.common_blocks.values())
            else:
                self._common_blocks = (analyze_result or {}).get("common_blocks", [])
        elif analyze_result:
            self._common_blocks = analyze_result.get("common_blocks", [])
        else:
            self._common_blocks = []

        if not analyze_result:
            return
        self._call_graph = analyze_result.get("call_graph", [])
        # Extract elemental function names from global_symbols
        self._elemental_funcs = set()
        gs = analyze_result.get("global_symbols", {})
        for f in gs.get("functions", []):
            if f.get("is_elemental"):
                self._elemental_funcs.add(f["name"].lower())
        for s in gs.get("subroutines", []):
            if s.get("is_elemental"):
                self._elemental_funcs.add(s["name"].lower())
        # Build func_def_file from call graph — only set entries for callees
        # NOT already known from _build_cross_file_map, and ONLY if the callee
        # is in a DIFFERENT file than the caller (same file means it's either
        # a local forward ref or native Fortran — no cross-file header needed).
        for edge in self._call_graph:
            callee = edge.get("callee", "").lower()
            f = edge.get("caller_file", "")
            if callee and f and callee not in self._func_def_file:
                # Check if any parsed file defines this callee by verifying
                # _file_id_to_header has a different file mapping for it.
                pass  # Let _add_include_for_call handle forward decls for native Fortran

    def build_cross_file_map(self, parse_result: dict):
        """Build cross-file function→file_id and file_id→header maps.
        
        Must be called once before processing individual files, using the
        full parse result so that cross-file CALL references can emit
        #include directives for the defining file's header.
        """
        self._build_cross_file_map(parse_result)

    def _build_cross_file_map(self, parse_result: dict):
        """Build function→file_id and file_id→header maps from all parse result files.
        
        Maps every unit name (subroutine, function, entry, contained subprogram)
        to the file_id of the file that defines it, and file_ids to header names.
        """
        import os
        for finfo in parse_result.get("files", []):
            fid = finfo.get("id", "")
            src_path = finfo.get("source_path", "")
            base = os.path.splitext(os.path.basename(src_path))[0]
            self._file_id_to_header[fid] = f"{base}.h"
            for unit in finfo.get("units", []):
                utype = unit.get("__type__", "")
                uname = unit.get("name", "")
                if utype in ("Program", "Subroutine", "Function", "Module"):
                    if uname:
                        self._func_def_file[uname.lower()] = fid
                        # Count non-alt-return params
                        nparams = sum(1 for p in unit.get("params", [])
                                      if not (isinstance(p, str) and p == "*"))
                        self._func_param_count[uname.lower()] = nparams
                for entry in unit.get("entries", []):
                    ename = entry.get("name", "").lower()
                    if ename:
                        self._func_def_file[ename] = fid
                        nparams = sum(1 for p in entry.get("params", [])
                                      if not (isinstance(p, str) and p == "*"))
                        self._func_param_count[ename] = nparams
                for contained in unit.get("contains", []):
                    cname = contained.get("name", "").lower()
                    if cname:
                        self._func_def_file[cname] = fid

    def _add_cross_file_includes(self, unit: dict, includes: list, forward_decls: list = None):
        """Scan unit body for CALL statements to functions defined in other files.
        
        Adds 'header_name.h' to the includes list for each cross-file reference.
        When the defining file has no header (native Fortran), adds a forward
        declaration instead.
        """
        body = unit.get("body", [])
        self._scan_cross_includes(body, includes, forward_decls)
        for sub in unit.get("contains", []):
            self._scan_cross_includes(sub.get("body", []), includes, forward_decls)

    def _scan_cross_includes(self, body: list, includes: list, forward_decls: list = None):
        """Recursively scan body for CALL/ASTNode references to cross-file functions."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            tt = stmt.get("__type__", "")
            if tt == "Call":
                cname = stmt.get("name", "").lower()
                self._add_include_for_call(cname, includes, forward_decls)
            # Recurse into nested bodies
            for val in stmt.values():
                if isinstance(val, list):
                    self._scan_cross_includes(val, includes, forward_decls)
                elif isinstance(val, dict) and "body" in val:
                    blist = val["body"]
                    if isinstance(blist, list):
                        self._scan_cross_includes(blist, includes, forward_decls)

    def _add_include_for_call(self, cname: str, includes: list, forward_decls: list = None):
        """Add the defining file's header for a cross-file call.
        If the defining file has no header (not converted to C++), emit a
        forward declaration so the C++ compiler can resolve the symbol."""
        def_fid = self._func_def_file.get(cname)
        if def_fid:
            if def_fid == self._current_file_id:
                return  # Defined in the current file — no forward decl needed
            hdr = self._file_id_to_header.get(def_fid)
            if hdr:
                if hdr not in includes:
                    includes.append(f'"{hdr}"')
                return
        # Function is NOT in a converted file (native Fortran) or
        # NOT in the parse result at all. Emit forward declaration.
        if forward_decls is None:
            return
        if cname in self._contained_lambda_names:
            return  # Lambda, not an external function
        nargs = self._call_arg_counts.get(cname, 0)
        if nargs > 0:
            param_names = [f"void* _p_{ai}" for ai in range(nargs)]
            fdecl = f"f2c_integer {cname}_({', '.join(param_names)})"
        else:
            fdecl = f"f2c_integer {cname}_(void)"
        if fdecl not in forward_decls:
            forward_decls.append(fdecl)

    # ═══════════════════════════════════════════════════════════════
    # Program unit transformation
    # ═══════════════════════════════════════════════════════════════

    def _transform_unit(self, unit: dict, source_path: str,
                         contained_subs: List[dict] = None) -> Optional[CppFunction]:
        """Transform a Program/Subroutine/Function into a CppFunction.
        
        Args:
            unit: The Fortran unit to transform
            source_path: Original source file path
            contained_subs: Contained subprograms to emit as lambdas inside this unit
        """
        unit_type = unit.get("__type__", "")
        name = unit.get("name", "")

        if unit_type == "Subroutine":
            return self._transform_subroutine(unit, contained_subs=contained_subs)
        elif unit_type == "Function":
            return self._transform_function(unit, contained_subs=contained_subs)
        elif unit_type == "Program":
            return self._transform_program(unit, contained_subs=contained_subs)
        elif unit_type == "BlockData":
            # Block data is emitted as global COMMON initialization
            return None
        return None

    def _transform_program(self, unit: dict,
                            contained_subs: List[dict] = None) -> CppFunction:
        """Transform a Fortran PROGRAM into a ``main()`` function."""
        prog_name = unit.get("name", "prog")

        # Programs don't have parameters — scope handles isolation
        self.symtab.enter_scope(prog_name)
        self._prepopulate_contained_names(contained_subs)
        body_stmts, declared, _early = self._transform_unit_body(unit)

        # Prepend CONTAINS subprograms as lambdas — insert AFTER all variable
        # declarations so parent scope variables are visible to [&] capture.
        if contained_subs:
            cont_lambdas = self._transform_contained_subs_as_lambdas(contained_subs, prog_name)
            insert_at = 0
            for i, s in enumerate(body_stmts):
                if isinstance(s, CppVarDecl):
                    insert_at = i + 1
            body_stmts = body_stmts[:insert_at] + cont_lambdas + body_stmts[insert_at:]

        all_body: List[CppStatement] = []
        all_body.append(CppExprStmt(expr_obj=CppRawExpr(text="f2c::init_command_args(argc, argv)")))

        file_id = getattr(self, '_current_file_id', '')
        # COMMON blocks handled by _local_common_blocks (scanned from body)
        # Skip members that are EQUIVALENCE aliases (they get their own reference)
        equiv_skip = self._get_equiv_aliased_names(unit.get("body", []))
        for cb in self._local_common_blocks:
            self._add_common_refs_to_body(cb, all_body, skip_names=equiv_skip)

        all_body.extend(body_stmts)

        self.symtab.exit_scope()
        func = CppFunction(
            name="main",
            return_type=CppFundamentalType("int", self.int_width),
            params=[CppParam("argc", CppFundamentalType("int", self.int_width), is_void_ptr=False),
                    CppParam("argv", CppFundamentalType("char", 1), is_void_ptr=False)],
            body=all_body,
            early_decls=_early,
            comment=f"PROGRAM {prog_name}",
        )
        return func

    def _collect_data_init(self, stmt: dict, data_map: Dict[str, str]):
        """Extract variable -> initializer mapping from a DataStmt.

        The parser may emit:
          - N targets + N values (1:1 pairing)
          - 1 target + M values (all values for a single array variable)
        Handles both cases by accumulating values for array variables
        into a braced initializer list ``{val1, val2, ...}``.
        """
        targets = stmt.get("targets", [])
        values = stmt.get("values", [])
        if len(targets) == 1 and len(values) > 1:
            # Single target with multiple values: array DATA initializer
            t = targets[0]
            if isinstance(t, dict):
                tname = t.get("name", "").lower()
                all_vals = []
                for v in values:
                    if isinstance(v, dict):
                        init_expr = self._transform_literal(v)
                        if init_expr:
                            init_str = init_expr.render() if hasattr(init_expr, "render") else str(init_expr)
                            all_vals.append(init_str)
                if tname and all_vals:
                    data_map[tname] = "{" + ", ".join(all_vals) + "}"
        else:
            for t, v in zip(targets, values):
                if isinstance(t, dict) and isinstance(v, dict):
                    tname = t.get("name", "").lower()
                    init_expr = self._transform_literal(v)
                    if tname and init_expr:
                        init_str = init_expr.render() if hasattr(init_expr, "render") else str(init_expr)
                        data_map[tname] = init_str

    def _collect_all_idents(self, node, result: set):
        """Recursively collect all identifier names from a statement tree."""
        if isinstance(node, dict):
            ntype = node.get("__type__", "")
            if ntype == "Identifier":
                name = node.get("name", "")
                if name:
                    result.add(name.lower())
            # Collect names from reference-type nodes that store name directly
            # (ArrayRef, Substring, etc. store the variable name as a string key,
            # not as an Identifier child — without this the implicit typing
            # for those variables would be missing)
            # Skip Call — its name is a subroutine, not a variable needing typing.
            elif ntype and node.get("name") and ntype != "Call":
                name = node.get("name", "")
                if name and isinstance(name, str):
                    result.add(name.lower())
            # Collect DO loop variable name
            if ntype == "DoLoop":
                dv = node.get("var_name", "")
                if dv:
                    result.add(dv.lower())
            # Collect alternate return variable (Return stmt with alternate_var)
            if ntype == "Return":
                av = node.get("alternate_var", "")
                if av:
                    result.add(av.lower())
            # Recurse into all dict/list values
            for key, val in node.items():
                if key in ("__type__", "node_type", "resolved_type"):
                    continue
                if isinstance(val, dict):
                    self._collect_all_idents(val, result)
                elif isinstance(val, list):
                    for item in val:
                        self._collect_all_idents(item, result)
        elif isinstance(node, list):
            for item in node:
                self._collect_all_idents(item, result)

    def _add_common_refs_from_dict(self, cb: dict, body: List[CppStatement]):
        """Add COMMON refs from analyze.json dict entry."""
        name = cb.get("name", "")
        for m in cb.get("members", []):
            mname = m.get("name", "")
            mtype = m.get("type", "") or "INTEGER"
            mtype_ft = FortranType.from_decl(mtype, kind=0, length=0)
            cpp_type = fortran_to_cpp_type(mtype_ft, flags=self._type_flags)
            cpp_name = _cpp_type_name(cpp_type)
            body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::common_ref<{cpp_name}> {mname}")))
        reg_names = [m.get("name", "") for m in cb.get("members", [])]
        if reg_names:
            body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"F2C_COMMON({name}), {', '.join(reg_names)}")))

    def _add_hidden_char_len_params(self, params: List[CppParam]) -> None:
        """Add hidden length parameters for character*(*) dummy arguments.
        
        Fortran CHARACTER*(*) parameters have an implicit hidden length argument
        passed after the void* data pointer. This sets ``is_assumed_char`` on the
        original parameter and appends the hidden ``_f2c_len_{name}`` param.
        """
        for p in list(params):
            if not p.is_void_ptr:
                continue
            sym = self.symtab.lookup(p.name)
            if sym and isinstance(sym.cpp_type, CppStringType) and sym.char_len < 0:
                p.is_assumed_char = True
                params.append(CppParam(
                    name=f"_f2c_len_{p.name}",
                    type=CppFundamentalType("f2c_len", self.int_width),
                    is_void_ptr=False,
                ))

    def _has_alternate_returns(self, unit: dict) -> bool:
        """Check if a subroutine has alternate return parameters (*)."""
        for p in unit.get("params", []):
            if isinstance(p, dict) and p.get("type") == "alt_return":
                return True
            if isinstance(p, str) and p == "*":
                return True
        return False

    def _collect_alternate_return_labels(self, unit: dict) -> list:
        """Collect alternate return label configs from body."""
        labels = []
        for stmt in unit.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Call":
                al = stmt.get("alternate_return_labels", [])
                if al:
                    for lbl in al:
                        if isinstance(lbl, int) and lbl > 0:
                            labels.append(lbl)
        return sorted(set(labels))

    def _transform_contained_subs_as_lambdas(self, contained_subs: List[dict],
                                               unit_name: str) -> List[CppStatement]:
        """Transform CONTAINS subprograms into C++ lambda declarations.
        
        Returns a list of CppLambda statements prependable to the parent body.
        Each lambda uses [&] capture for automatic host variable access.
        """
        lambdas: List[CppStatement] = []
        if not contained_subs:
            return lambdas
        for sub in contained_subs:
            stype = sub.get("__type__", "")
            if stype not in ("Subroutine", "Function"):
                continue
            sname = sub.get("name", "").lower()
            self._contained_lambda_names.add(sname)
            has_alt_ret = self._has_alternate_returns(sub)
            self.symtab.enter_scope(f"{unit_name}_contained_{sname}")
            params = self._transform_params(sub.get("params", []))
            for p in params:
                self.symtab.declare(p.name, is_parameter=True)
            sub_body_stmts, sub_declared, _early_sub = self._transform_unit_body(sub)
            self._resolve_param_types(params, sub_declared)
            for p in list(params):
                if not p.is_void_ptr:
                    continue
                sym = self.symtab.lookup(p.name)
                if sym and isinstance(sym.cpp_type, CppStringType) and sym.char_len < 0:
                    p.is_assumed_char = True
                    params.append(CppParam(
                        name=f"_f2c_len_{p.name}",
                        type=CppFundamentalType("f2c_len", 4),
                        is_void_ptr=False,
                    ))
            self.symtab.exit_scope()
            # Remove lambda-local declarations that shadow parent host variables.
            # With [&] capture and lambdas placed after all parent decls, parent
            # variables are accessible without redeclaration in lambda body.
            if sub_body_stmts:
                parent_vars = set()
                for name, _ in self.symtab.items():
                    vs = self.symtab.lookup(name)
                    if vs and vs.sym_type == "VARIABLE" and not vs.is_parameter and not vs.is_common:
                        parent_vars.add(name)
                filtered = []
                for s in sub_body_stmts:
                    if isinstance(s, CppVarDecl) and s.name.lower() in parent_vars:
                        continue
                    filtered.append(s)
                sub_body_stmts = filtered
            if stype == "Function":
                ret_ft = FortranType.from_decl(sub.get("return_type", "INTEGER"),
                                               kind=sub.get("return_kind", 0), length=0)
                ret_type = fortran_to_cpp_type(ret_ft, flags=self._type_flags)
                lam = CppLambda(
                    name=sname, params=params, body=sub_body_stmts,
                    return_type=ret_type,
                    comment=f"CONTAINS {stype} {sname}",
                )
            else:
                ret_type = CppFundamentalType("f2c_integer", 4) if has_alt_ret else None
                lam = CppLambda(
                    name=sname, params=params, body=sub_body_stmts,
                    return_type=ret_type,
                    comment=f"CONTAINS {stype} {sname}",
                )
            lambdas.append(lam)
        return lambdas

    def _prepopulate_contained_names(self, contained_subs: List[dict] = None):
        """Pre-populate _contained_lambda_names before body transform.
        This ensures _transform_call resolves contained sub calls to lambda names,
        not F2C_ABI_PROC, even though the lambda is created after the body scan."""
        if contained_subs:
            for sub in contained_subs:
                sname = sub.get("name", "").lower()
                if sname:
                    self._contained_lambda_names.add(sname)

    def _transform_subroutine(self, unit: dict, source_path: str = "",
                               contained_subs: List[dict] = None) -> Optional[CppFunction]:
        """Transform a Fortran SUBROUTINE into a CppFunction."""
        entries = unit.get("entries", [])
        if entries:
            return None

        name = unit.get("name", "").lower()
        self.symtab.enter_scope(name)

        has_alt_ret = self._has_alternate_returns(unit)

        params = self._transform_params(unit.get("params", []))
        for p in params:
            self.symtab.declare(p.name, is_parameter=True)

        # Pre-populate contained names BEFORE body transform
        self._prepopulate_contained_names(contained_subs)

        body_stmts, declared, _early = self._transform_unit_body(unit)

        # Prepend CONTAINS subprograms as lambdas — insert AFTER all variable
        # declarations so parent scope variables are visible to [&] capture.
        if contained_subs:
            cont_lambdas = self._transform_contained_subs_as_lambdas(contained_subs, name)
            insert_at = 0
            for i, s in enumerate(body_stmts):
                if isinstance(s, CppVarDecl):
                    insert_at = i + 1
            body_stmts = body_stmts[:insert_at] + cont_lambdas + body_stmts[insert_at:]

        comm_refs: List[CppStatement] = []
        equiv_skip = self._get_equiv_aliased_names(unit.get("body", []))
        for cb in self._local_common_blocks:
            self._add_common_refs_to_body(cb, comm_refs, skip_names=equiv_skip)
        body_stmts = comm_refs + body_stmts

        self._resolve_param_types(params, declared)

        unit_body = unit.get("body", [])
        body_calls = {s.get("name", "").lower() for s in unit_body if isinstance(s, dict) and s.get("__type__") == "Call"}
        for p in params:
            if p.name.lower() in body_calls and hasattr(p.type, 'name') and p.type.name != "void":
                p.type = CppFundamentalType("void", 0)

        self._add_hidden_char_len_params(params)

        params = self._pad_params_to_max_call(name, params)

        if has_alt_ret:
            body_stmts.insert(0, CppVarDecl(name="_f2c_alt_ret",
                                              type=CppFundamentalType("f2c_integer", self.int_width),
                                              init="0"))
            self._replace_returns_with_alt(body_stmts)
            self.symtab.exit_scope()
            return CppFunction(
                name=f"F2C_ABI_PROC({name})",
                return_type=CppFundamentalType("f2c_integer", self.int_width),
                params=params,
                body=body_stmts,
            early_decls=_early,
            )

        self.symtab.exit_scope()
        return CppFunction(
            name=f"F2C_ABI_PROC({name})",
            return_type=CppFundamentalType("void", 0),
            params=params,
            body=body_stmts,
            early_decls=_early,
        )

    def _replace_returns_with_alt(self, stmts):
        """Recursively replace bare CppReturn with return _f2c_alt_ret."""
        for i, s in enumerate(stmts):
            if isinstance(s, CppReturn):
                stmts[i] = CppExprStmt(expr_obj=CppRawExpr(text="return _f2c_alt_ret"))
            elif isinstance(s, CppIf):
                self._replace_returns_with_alt(s.then_body)
                self._replace_returns_with_alt(s.else_body)
            elif isinstance(s, CppFor):
                self._replace_returns_with_alt(s.body)
            elif isinstance(s, CppCompound):
                self._replace_returns_with_alt(s.stmts)
            elif isinstance(s, CppSwitch):
                for c in s.cases:
                    self._replace_returns_with_alt(c.body)

    def _get_equiv_aliased_names(self, body: list) -> set:
        """Get variable names that are EQUIVALENCE aliases (not the primary of their group).

        Uses the same COMMON-backed reordering logic as _emit_equiv_aliases:
        if a group has a COMMON-backed member, it becomes the primary and
        the rest are aliases.  These alias names should NOT get COMMON block
        refs emitted, since the equivalence alias already provides a reference.
        """
        aliased = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Equivalence":
                for group in stmt.get("groups", []):
                    if len(group) < 2:
                        continue
                    # Same COMMON-preferred reordering as _emit_equiv_aliases
                    common_idx = -1
                    for mi, member in enumerate(group):
                        mname = member.get("name", "") if isinstance(member, dict) else ""
                        if mname:
                            msym = self.symtab.lookup(mname.lower())
                            if msym and msym.is_common:
                                common_idx = mi
                                break
                    start = 1 if common_idx <= 0 else 0
                    for member in group[start:]:
                        if common_idx > 0 and member is group[common_idx]:
                            continue
                        mname = member.get("name", "") if isinstance(member, dict) else ""
                        if mname:
                            aliased.add(mname.lower())
        return aliased

    def _add_common_refs_to_body(self, cb: CppCommonBlock, body: List[CppStatement],
                                  skip_names: set = None):
        """Add COMMON ref/registration statements to a function body as CppExprStmts.

        Args:
            cb: The COMMON block descriptor.
            body: Target statement list to append to.
            skip_names: Optional set of lowercase variable names to skip
                        (e.g. variables that are EQUIVALENCE aliased).
        """
        skip_names = skip_names or set()
        filtered_members = [m for m in cb.members if m.name.lower() not in skip_names]
        for m in filtered_members:
            safe_name = m.name.lower()
            cpp_name = _cpp_type_name(m.type)
            mdims = self._common_member_dims.get(safe_name)
            if not mdims:
                sym = self.symtab.lookup(safe_name)
                if sym and sym.dimensions:
                    mdims = sym.dimensions
            if mdims:
                dim_strs = []
                for d in mdims:
                    if isinstance(d, list):
                        s = str(d[-1]) if len(d) <= 2 else str(d)
                    else:
                        s = str(d)
                    # Lowercase the dimension string so Fortran PARAMETER names
                    # like N3Dmax become n3dmax (C++ variable names are lowercase).
                    dim_strs.append(s.lower())
                ndim = len(dim_strs)
                body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::arr<{cpp_name}, {ndim}> {safe_name};")))
                body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name}._dims = {{{', '.join(dim_strs)}}};")))
            else:
                body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::common_ref<{cpp_name}> {safe_name}")))
        reg_names = [m.name.lower() for m in filtered_members]
        if reg_names:
            if cb.cpp_name == "__BLNK__" or cb.name == "":
                # Blank COMMON: use explicit _bind() calls (no F2C_COMMON macro)
                body.append(CppExprStmt(expr_obj=CppRawExpr(text="{ int _f2c_ofs_ = 0;")))
                for m in filtered_members:
                    safe_name = m.name.lower()
                    body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name}._bind(__BLNK__, _f2c_ofs_);")))
                body.append(CppExprStmt(expr_obj=CppRawExpr(text="}")))
            else:
                body.append(CppExprStmt(expr_obj=CppRawExpr(text=f"F2C_COMMON({cb.name}), {', '.join(reg_names)}")))

    def _transform_subroutine_with_entries(self, unit: dict) -> List[CppFunction]:
        """Transform a subroutine with ENTRY points into multiple functions."""
        functions = []
        body = unit.get("body", [])
        parent_name = unit.get("name", "").lower()
        self.symtab.enter_scope(parent_name)
        params = self._transform_params(unit.get("params", []))
        for p in params:
            self.symtab.declare(p.name, is_parameter=True)
        declared: Dict[str, CppType] = {}

        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                self._collect_declared_types(stmt, declared)
        self._resolve_param_types(params, declared)

        # Main function body (all statements including entry section)
        main_body, local_declared, _early = self._transform_unit_body(unit)

        # Collect local vars that must be shared across all entry points.
        # These become file-scope static globals referenced by all entry functions.
        # Skip: subroutine parameters, COMMON members, and entry point parameters.
        entry_param_names = set()
        for e in unit.get("entries", []):
            for p in e.get("params", []):
                pname = p.get("name", "") if isinstance(p, dict) else str(p)
                if pname and pname != "*":
                    entry_param_names.add(pname.lower())
        shared_var_names: set = set()
        shared_globals: List[CppGlobalVar] = []
        equiv_aliased = self._get_equiv_aliased_names(body)
        for vname, cpp_type in local_declared.items():
            sym = self.symtab.lookup(vname)
            if sym and (sym.is_parameter or sym.is_common):
                continue
            if vname in entry_param_names:
                continue
            if vname in equiv_aliased:
                continue
            safe_vname = _safe_ident(vname)
            shared_var_names.add(safe_vname)
            shared_globals.append(CppGlobalVar(
                name=safe_vname,
                type=cpp_type,
                is_static=True,
                init="{0}",
            ))
        if shared_globals:
            self._pending_global_decls.extend(shared_globals)

        def _remove_shared_vars(body: List[CppStatement]) -> List[CppStatement]:
            return [s for s in body
                    if not (isinstance(s, CppVarDecl) and s.name.lower() in shared_var_names)]

        main_body = _remove_shared_vars(main_body)

        # Add COMMON block refs for the main body
        main_comm_refs: List[CppStatement] = []
        for cb in self._local_common_blocks:
            equiv_sk = self._get_equiv_aliased_names(body)
            self._add_common_refs_to_body(cb, main_comm_refs, skip_names=equiv_sk)
        main_body = main_comm_refs + main_body

        # Parent has no alternate returns (Fortran *params are on entries, not parent)
        parent_has_alt = self._has_alternate_returns(unit)
        entry_has_alt = any(e.get("alternate_returns", 0) > 0
                            for e in unit.get("entries", []))
        if parent_has_alt:
            main_body.insert(0, CppVarDecl(name="_f2c_alt_ret",
                              type=CppFundamentalType("f2c_integer", 4),
                              init="0"))
            self._replace_returns_with_alt(main_body)
        elif entry_has_alt:
            main_body.insert(0, CppVarDecl(name="_f2c_alt_ret",
                              type=CppFundamentalType("f2c_integer", 4),
                              init="0"))
            # Dead alt-return expressions in the parent body (unreachable after
            # goto) contain the alt-return assignments. Strip the return part —
            # the assignment alone suffices for dead code and keeps the
            # declaration alive for the entry path.
            for s in main_body:
                if isinstance(s, CppExprStmt) and s.expr.endswith("; return _f2c_alt_ret"):
                    new_text = s.expr[:-len("; return _f2c_alt_ret")]
                    s.expr_obj = CppRawExpr(text=new_text)

        # Parent return type: f2c_integer if it has alt-returns, void otherwise
        parent_ret_type = (CppFundamentalType("f2c_integer", 4)
                          if parent_has_alt
                          else CppFundamentalType("void", 0))

        functions.append(CppFunction(
            name=f"F2C_ABI_PROC({parent_name})",
            return_type=parent_ret_type,
            params=self._pad_params_to_max_call(parent_name, list(params)),
            body=main_body,
            early_decls=_early,
        ))

        # Entry point functions (share body from body_pos)
        for entry in unit.get("entries", []):
            ename = entry.get("name", "").lower()
            ebody_pos = entry.get("body_pos", -1)
            entry_params = self._transform_params(entry.get("params", []))
            self._resolve_param_types(entry_params, declared)

            # Collect all identifiers used in the entry body range so we can
            # declare parent-level variables (like implicitly-typed variables
            # from ASSIGN statements) that aren't explicit Declaration nodes.
            entry_all_idents: set = set()
            for i in range(ebody_pos, len(body)):
                self._collect_all_idents(body[i], entry_all_idents)

            # Data inits for the entry body
            data_inits: Dict[str, str] = {}
            for stmt in body:
                if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                    self._collect_data_init(stmt, data_inits)

            # Body from entry point onward
            entry_body: List[CppStatement] = []
            emitted_entry_vars: set = set()
            # Mark entry parameters as already emitted (they're void* args)
            for p in entry_params:
                emitted_entry_vars.add(p.name.lower())
            for i in range(ebody_pos, len(body)):
                stmt = body[i]
                if isinstance(stmt, dict):
                    stmt_label = stmt.get("label", 0)
                    if stmt_label:
                        entry_body.append(CppLabel(label=stmt_label))
                    s = self._transform_statement(stmt, declared)
                    if s is not None:
                        for s_item in (s if isinstance(s, list) else [s]):
                            if isinstance(s_item, CppVarDecl):
                                vn = s_item.name.lower()
                                if vn in data_inits:
                                    s_item.init = data_inits[vn]
                                    s_item.is_static = True
                                emitted_entry_vars.add(vn)
                            entry_body.append(s_item)

            # Add parent-level variable declarations not yet emitted in the
            # entry body (implicitly-typed variables from parent scope).
            parent_vars_to_declare = []
            param_names = {p.name.lower() for p in entry_params}
            for name in sorted(entry_all_idents):
                low = name.lower()
                if low in param_names or low in emitted_entry_vars or low in shared_var_names:
                    continue
                if low in equiv_aliased:
                    continue
                sym = self.symtab.lookup(low)
                if sym and not sym.is_common:
                    cpp_type = sym.cpp_type or CppFundamentalType("f2c_integer", self.int_width)
                    parent_vars_to_declare.append(
                        CppVarDecl(name=_safe_ident(low), type=cpp_type))

            entry_body = parent_vars_to_declare + entry_body
            # Keep shared-variable declarations in entry bodies — they may be
            # referenced in dead code from other entry points.  The compiler
            # will optimize unused variables away.

            # Add COMMON block refs for entry body (before EQUIVALENCE aliases)
            entry_comm_refs: List[CppStatement] = []
            for cb in self._local_common_blocks:
                equiv_sk = self._get_equiv_aliased_names(body)
                self._add_common_refs_to_body(cb, entry_comm_refs, skip_names=equiv_sk)

            # Emit EQUIVALENCE aliases (into a temp list, then prepend)
            eq_stmts: List[CppStatement] = []
            eq_groups = []
            for stmt in body:
                if isinstance(stmt, dict) and stmt.get("__type__") == "Equivalence":
                    for group in stmt.get("groups", []):
                        if len(group) >= 2:
                            eq_groups.append(group)
            if eq_groups:
                eq_dummy = [CppVarDecl(name="__dummy__", type=CppFundamentalType("f2c_integer", 4))]
                self._emit_equiv_aliases(eq_dummy, eq_groups, local_declared)
                eq_stmts = [s for s in eq_dummy if not (isinstance(s, CppVarDecl) and s.name == "__dummy__")]

            entry_body = entry_comm_refs + eq_stmts + entry_body

            # Check if entry GOTOs reference labels defined in the parent body
            # section (before body_pos). This includes CppGoto AND CppExprStmt
            # containing 'goto label_' (from alt-return dispatch).
            def _collect_goto_labels(stmts):
                result = set()
                for s in stmts:
                    if isinstance(s, CppGoto) and s.label > 0:
                        result.add(s.label)
                    if isinstance(s, CppExprStmt):
                        import re
                        m = re.search(r'goto label_(\d+)', s.expr)
                        if m:
                            result.add(int(m.group(1)))
                    if isinstance(s, CppIf):
                        result.update(_collect_goto_labels(s.then_body))
                        result.update(_collect_goto_labels(s.else_body))
                    if isinstance(s, CppCompound):
                        result.update(_collect_goto_labels(s.stmts))
                    if isinstance(s, CppFor):
                        result.update(_collect_goto_labels(s.body))
                    if isinstance(s, CppSwitch):
                        for c in s.cases:
                            result.update(_collect_goto_labels(c.body))
                return result
            entry_goto_targets = _collect_goto_labels(entry_body)

            # Check if entry GOTOs reference labels defined in the parent body
            # section (before ebody_pos). Include those labels and their trailing
            # statements so the goto targets are present in the entry function.
            if entry_goto_targets:
                for i in range(ebody_pos):
                    stmt = body[i]
                    if isinstance(stmt, dict):
                        sl = stmt.get("label", 0)
                        if sl > 0 and sl in entry_goto_targets:
                            entry_body.append(CppLabel(label=sl))
                            for j in range(i + 1, ebody_pos):
                                ps = body[j]
                                if isinstance(ps, dict):
                                    psl = ps.get("label", 0)
                                    if psl > 0:
                                        entry_body.append(CppLabel(label=psl))
                                    pstmts = self._transform_statement(ps, declared)
                                    if pstmts is not None:
                                        for p in pstmts if isinstance(pstmts, list) else [pstmts]:
                                            entry_body.append(p)
                            break

            e_alt_returns = entry.get("alternate_returns", 0)

            # If no alt-returns on the entry itself, check if the goto-target
            # copying pulled in statements referencing _f2c_alt_ret (from the
            # parent's alt-return labels). If so, we need to declare it and
            # use integer return type.
            if e_alt_returns == 0:
                has_alt_ref = any(
                    "_f2c_alt_ret" in (s.expr if isinstance(s, CppExprStmt) else "")
                    or "_f2c_alt_ret" in (s.value if isinstance(s, CppReturn) else "")
                    for s in entry_body
                )
                if has_alt_ref:
                    e_alt_returns = 1

            if e_alt_returns > 0:
                entry_body.insert(0, CppVarDecl(name="_f2c_alt_ret",
                                  type=CppFundamentalType("f2c_integer", 4),
                                  init="0"))
                self._replace_returns_with_alt(entry_body)

            # Subroutine ENTRY with parameters may be called as a function
            # (e.g. RESULT = FACSF(ARG)). Return f2c_integer with "return 0;"
            # so the call compiles, matching the old generator's behavior.
            has_params = bool(entry_params)
            ret_type = (CppFundamentalType("f2c_integer", 4)
                        if e_alt_returns > 0 or has_params
                        else CppFundamentalType("void", 0))

            # For function-callable entries, replace bare returns with "return 0;"
            if has_params and e_alt_returns == 0:
                for i, s in enumerate(entry_body):
                    if isinstance(s, CppReturn) and not s.value:
                        entry_body[i] = CppReturn(value="0")

            functions.append(CppFunction(
                name=f"F2C_ABI_PROC({ename})",
                return_type=ret_type,
                params=self._pad_params_to_max_call(ename, entry_params),
                body=entry_body,
            early_decls=_early,
            ))

        self.symtab.exit_scope()
        return functions

    def _scan_local_common(self, body: list, declared: Dict[str, CppType]):
        """Detect COMMON blocks from the body directly (supplements analyze.json)."""
        import os
        for stmt in body:
            if not (isinstance(stmt, dict) and stmt.get("__type__") == "Declaration"):
                continue
            if stmt.get("var_type") != "COMMON":
                continue
            common_name = stmt.get("common_name", "")
            if not common_name:
                # Blank COMMON (//): use __BLNK__ 
                common_name_low = ""
                is_blank = True
            else:
                common_name_low = common_name.lower()
                is_blank = False
            members = stmt.get("variables", [])
            cb_members = []
            offset = 0
            for m in members:
                mname = m.get("name", "")
                if not mname:
                    continue
                mdims = m.get("dimension", [])
                mtype = declared.get(mname.lower())
                if mtype is None:
                    # Check symbol table before defaulting to real
                    sym = self.symtab.lookup(mname.lower())
                    mtype = sym.cpp_type if (sym and sym.cpp_type) else CppFundamentalType("f2c_real", self.int_width)
                # Extract element type: if mtype is an array, use its element type
                # (_add_common_refs_to_body handles the array wrapping separately).
                if isinstance(mtype, CppArrayType):
                    elem_type = mtype.element_type
                else:
                    elem_type = mtype
                cpp_type = CppFundamentalType(
                    name=_cpp_type_name(elem_type),
                    size=elem_type.size if hasattr(elem_type, 'size') else self.int_width,
                )
                elem_size = cpp_type.size
                if mdims:
                    # Compute total array element count from dimensions
                    total_elems = 1
                    for d in mdims:
                        if isinstance(d, list):
                            total_elems *= d[-1] if len(d) <= 2 else int(str(d))
                        elif isinstance(d, int):
                            total_elems *= d
                        else:
                            try:
                                total_elems *= int(str(d))
                            except (ValueError, TypeError):
                                pass
                    member_size = elem_size * total_elems
                    # Store dimension for later use in _add_common_refs_to_body
                    self._common_member_dims[mname.lower()] = mdims
                else:
                    member_size = elem_size
                cb_members.append(CppCommonMember(name=mname, type=cpp_type, offset=offset))
                offset += member_size
            if cb_members:
                # Deduplicate by common block name (blank matches blank)
                existing_idx = -1
                for idx, cb in enumerate(self._local_common_blocks):
                    cb_name_norm = cb.name if cb.name else ""
                    target_norm = common_name_low if common_name_low else ""
                    if cb_name_norm == target_norm:
                        existing_idx = idx
                        break
                if existing_idx >= 0:
                    # Merge members (skip duplicates)
                    existing = self._local_common_blocks[existing_idx]
                    existing_member_names = {m.name for m in existing.members}
                    for m in cb_members:
                        if m.name not in existing_member_names:
                            existing.members.append(m)
                            existing.size += m.type.size
                else:
                    if is_blank:
                        self._local_common_blocks.append(CppCommonBlock(
                            name="",
                            cpp_name="__BLNK__",
                            size=max(offset, 4096),
                            members=cb_members,
                        ))
                    else:
                        self._local_common_blocks.append(CppCommonBlock(
                            name=common_name_low,
                            cpp_name=f"{common_name_low}_",
                            size=offset,
                            members=cb_members,
                        ))
                for m in members:
                    mname = m.get("name", "").lower()
                    existing = self.symtab.lookup(mname)
                    if existing and existing.cpp_type is not None:
                        # Preserve existing type info (e.g. from DIMENSION decl)
                        self.symtab.declare(mname, is_common=True,
                                            cpp_type=existing.cpp_type,
                                            is_array=existing.is_array,
                                            dimensions=existing.dimensions)
                    else:
                        self.symtab.declare(mname, is_common=True)

    def _scan_unit_body(self, unit: dict) -> tuple:
        """Phase 1: scan a program unit body, build symbol table.

        Returns (declared, data_inits, equiv_groups, param_values).
        All scanning side effects (symtab, _format_labels) happen here.
        """
        body = unit.get("body", [])
        declared: Dict[str, CppType] = {}
        data_inits: Dict[str, str] = {}
        equiv_groups: List[list] = []
        self._reset_unit_state()

        for stmt in body:
            if isinstance(stmt, dict):
                tt = stmt.get("__type__")
                if tt == "Declaration":
                    self._collect_declared_types(stmt, declared)
                elif tt == "DataStmt":
                    self._collect_data_init(stmt, data_inits)
                elif tt == "Equivalence":
                    for group in stmt.get("groups", []):
                        if len(group) >= 2:
                            equiv_groups.append(group)

        for name, sym in self.symtab.items():
            if sym.sym_type == "VARIABLE" and sym.cpp_type is not None:
                if name not in declared:
                    declared[name] = sym.cpp_type

        # ── Resolve implicit types from HIR passes (no fallback) ──
        if self.ctx is not None:
            unit_name = unit.get("name", "implied")
            file_id = getattr(self, '_current_file_id', '')
            implicit_types = getattr(self.ctx, 'implicit_types', {}).get((file_id, unit_name))
            if implicit_types:
                for vname, cpp_type in implicit_types.items():
                    self.symtab.declare(vname, cpp_type=cpp_type)

        for name, sym in self.symtab.items():
            if sym.sym_type == "VARIABLE" and sym.cpp_type is not None:
                if name not in declared:
                    declared[name] = sym.cpp_type

        self._scan_local_common(body, declared)

        for name, sym in self.symtab.items():
            if sym.sym_type == "VARIABLE" and sym.cpp_type is not None:
                if name not in declared:
                    declared[name] = sym.cpp_type

        param_values: Dict[str, str] = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                if stmt.get("var_type") == "PARAMETER":
                    for vi in stmt.get("variables", []):
                        vname = vi.get("name", "").lower()
                        iv = vi.get("initial_value")
                        if iv and isinstance(iv, dict):
                            iv_type = iv.get("__type__")
                            if iv_type == "Literal" and iv.get("lit_type") != "COMPLEX":
                                val_str = self._transform_literal(iv)
                                if val_str:
                                    param_values[vname] = val_str
                            elif iv_type == "Literal" and isinstance(iv.get("value"), list):
                                parts = iv.get("value", [])
                                # Parts may be Literal or Identifier (PARAMETER ref)
                                real_s = self._expr_str(parts[0]) if parts else "0"
                                imag_s = self._expr_str(parts[1]) if len(parts) > 1 else "0"
                                param_values[vname] = f"f2c_complex({real_s}, {imag_s})"
                            else:
                                val_str = self._expr_str(iv)
                                if val_str:
                                    param_values[vname] = val_str

        self._format_labels = self._collect_format_labels(unit)

        # USE statements: new codegen doesn't propagate module PARAMETER values
        # (types only). Skip them rather than failing — the module-provided
        # symbols may still be resolved from the symtab if the module was
        # converted first, or will fall through to implicit typing.
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "UseStmt":
                mod_name = stmt.get("name", "?")
                print(f"  [NOTE] USE {mod_name} — module symbols not propagated", file=sys.stderr)

        for vname in data_inits:
            if vname.lower() not in {k.lower() for k in declared}:
                first = vname[0].lower() if vname else 'i'
                is_int = first in 'ijklmn'
                cpp_name = "f2c_integer" if is_int else "f2c_real"
                declared[vname.lower()] = CppFundamentalType(name=cpp_name, size=self.int_width)

        return declared, data_inits, equiv_groups, param_values

    def _emit_unit_body(self, body: list, declared: Dict[str, CppType],
                         data_inits: Dict[str, str],
                         param_values: Dict[str, str],
                         equiv_groups: List[list]) -> List[CppStatement]:
        """Phase 2: emit CppIR from a pre-scanned body.
        
        Returns (body_stmts, early_decls) where early_decls are declarations
        that must appear before the emitter's void* parameter dereference block
        (e.g. PARAMETER constants needed by f2c::arr constructors).
        """
        body_stmts: List[CppStatement] = []
        early_decls: List[CppStatement] = []
        emitted_vars: set = set()
        # Register PARAMETER variables as emitted (they are file-scope statics)
        for stmt in body:
            tt = stmt.get("__type__", "") if isinstance(stmt, dict) else ""
            if tt == "Declaration" and stmt.get("var_type") == "PARAMETER":
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname:
                        emitted_vars.add(vname)
        for stmt in body:
            tt = stmt.get("__type__", "") if isinstance(stmt, dict) else ""
            if tt in ("Format", "Interface", "UseStmt", "Equivalence"):
                continue
            stmt_label = stmt.get("label", 0) if isinstance(stmt, dict) else 0
            if stmt_label:
                # DoLoop: label handled inside _transform_do (placed at end of
                # loop body).  Emitting it here would deduplicate the inner
                # label, placing it before the for-loop and breaking goto-to-
                # terminal semantics (infinite loop).
                if tt != "DoLoop":
                    self._emit_label_once(stmt_label, body_stmts)

            s = self._transform_statement(stmt, declared)
            if s is not None:
                # s can be [] (handled by skipping) or [CppStatement...] (emitted)
                for s_item in (s if isinstance(s, list) else [s]):
                    if isinstance(s_item, CppVarDecl):
                        vn = s_item.name.lower()
                        if vn in emitted_vars and not s_item.init:
                            continue
                        if vn in data_inits:
                            s_item.is_static = True
                            # f2c::arr doesn't support brace-init from DATA,
                            # so skip init for arrays (default-construct instead).
                            if not isinstance(s_item.type, CppArrayType):
                                s_item.init = data_inits[vn]
                        if vn in param_values and s_item.init is None:
                            s_item.init = param_values[vn]
                            s_item.is_static = True
                        emitted_vars.add(vn)
                    body_stmts.append(s_item)
            elif tt == "ASTNode":
                nt = stmt.get("node_type", 0)
                if nt not in (20, 21):
                    pass
            elif tt not in ("", "Continue", "Declaration", "DataStmt",
                            "Format", "Interface", "UseStmt", "Equivalence",
                            "StructureDeclaration", "TypeDeclaration"):
                # _transform_statement returned None for this type
                # which means it's genuinely unhandled — warn but don't crash
                # during migration.
                if tt != "ASTNode":
                    print(f"  [TODO] Unhandled statement type: {tt}", file=sys.stderr)

        data_only_vars = {k.lower(): v for k, v in data_inits.items()
                         if not any(isinstance(s, CppVarDecl) and s.name.lower() == k.lower()
                                    for s in body_stmts)}
        for vname, init_str in data_only_vars.items():
            cpp_type = declared.get(vname, CppFundamentalType("f2c_real", self.real_width))
            body_stmts.insert(0, CppVarDecl(name=_safe_ident(vname), type=cpp_type, init=init_str, is_static=True))

        emitted_vnames = {s.name.lower().rstrip('_') for s in body_stmts if isinstance(s, CppVarDecl)}
        insert_pos = 0
        for i, s in enumerate(body_stmts):
            if isinstance(s, CppVarDecl):
                insert_pos = i + 1
        # Known intrinsic subroutine names that should not be auto-declared
        _intrinsic_sub_names = {"flush", "date_and_time"}
        for vname in sorted(declared.keys()):
            sym = self.symtab.lookup(vname)
            if sym and (sym.is_parameter or sym.is_common):
                continue
            if vname in _intrinsic_sub_names:
                continue
            if vname not in emitted_vnames and vname not in emitted_vars:
                body_stmts.insert(insert_pos, CppVarDecl(name=_safe_ident(vname), type=declared[vname]))
                insert_pos += 1

        if equiv_groups:
            self._emit_equiv_aliases(body_stmts, equiv_groups, declared)

        return body_stmts, []

    def _transform_unit_body(self, unit: dict) -> tuple:
        """Two-phase body transformation: scan then emit.

        Phase 1 (_scan_unit_body): build symbol table, collect types.
        Phase 2 (_emit_unit_body): emit CppIR statements.
        """
        body = unit.get("body", [])
        declared, data_inits, equiv_groups, param_values = self._scan_unit_body(unit)
        body_stmts, early_decls = self._emit_unit_body(body, declared, data_inits, param_values, equiv_groups)
        return body_stmts, declared, []

    def _emit_equiv_aliases(self, body_stmts: List[CppStatement],
                             equiv_groups: List[list],
                             declared: Dict[str, CppType]):
        """Emit EQUIVALENCE reference aliases as CppExprStmts.

        For each equivalence group, the first variable is the "primary"
        and subsequent variables get reference aliases.  When the same
        alias name appears in multiple groups (transitive equivalence),
        only the first alias is emitted.

        For array-to-array equivalences with index offsets (e.g.,
        EQUIVALENCE (a(2), b(1))), a pointer alias with offset computation
        is emitted so callers can use bracket indexing.
        """
        # Reorder equivalence groups: prefer COMMON-backed members as primary.
        # This ensures aliases that start before the primary's data buffer
        # land within the COMMON block's backing storage (typically 4096 bytes)
        # rather than before a small local Eigen allocation.
        for gi, group in enumerate(equiv_groups):
            if len(group) < 2:
                continue
            # Find a COMMON-backed member to use as primary
            common_primary_idx = -1
            for mi, member in enumerate(group):
                mname = member.get("name", "") if isinstance(member, dict) else ""
                if mname:
                    msym = self.symtab.lookup(mname.lower())
                    if msym and msym.is_common:
                        common_primary_idx = mi
                        break
            if common_primary_idx > 0:
                # Move the COMMON-backed member to the front
                equiv_groups[gi] = [group[common_primary_idx]] + [
                    m for i, m in enumerate(group) if i != common_primary_idx
                ]

        # Recalculate aliased names from potentially reordered groups
        aliased_names = set()
        for group in equiv_groups:
            for member in group[1:]:
                mname = member.get("name", "") if isinstance(member, dict) else ""
                if mname:
                    aliased_names.add(mname.lower())

        # Topological sort: groups where a members' primary is also an alias
        # in another group must be emitted after that group.
        all_primaries = {g[0].get("name", "").lower() if isinstance(g[0], dict) else "" for g in equiv_groups}
        equiv_groups.sort(key=lambda g: (
            1 if (g[0].get("name", "").lower() if isinstance(g[0], dict) else "") in aliased_names else 0,
        ))

        # Recalculate aliased names after sorting
        aliased_names = set()
        for group in equiv_groups:
            for member in group[1:]:
                mname = member.get("name", "") if isinstance(member, dict) else ""
                if mname:
                    aliased_names.add(mname.lower())

        # Detect EQUIVALENCE groups where CHARACTER variables of different
        # sizes share storage (e.g., EQUIVALENCE(S1*2, S2*3)).  These need a
        # char[N] buffer instead of aliasing one fstring from another.
        char_equiv_groups: set = set()  # set of (primary_low, mlow) tuples
        for group in equiv_groups:
            if len(group) < 2:
                continue
            primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
            primary_low = primary.lower()
            for member in group[1:]:
                mname = member.get("name", "") if isinstance(member, dict) else ""
                if not mname:
                    continue
                mlow = mname.lower()
                prim_type = declared.get(primary_low)
                alias_type = declared.get(mlow)
                if (isinstance(prim_type, CppStringType) and isinstance(alias_type, CppStringType)
                        and prim_type.length != alias_type.length):
                    char_equiv_groups.add((primary_low, mlow))
                    aliased_names.add(primary_low)  # primary also becomes a ref

        # Remove CppVarDecl for aliased names (they become reference aliases)
        # Check for complex EQUIVALENCE with array-element + substring offsets
        # that the new codegen cannot safely handle. Fall back to old codegen.
        for group in equiv_groups:
            if len(group) < 2:
                continue
            prim_idx = group[0].get("indices", []) if isinstance(group[0], dict) else []
            prim_ss = group[0].get("substr_start") if isinstance(group[0], dict) else None
            if prim_idx and (prim_ss is not None):
                for member in group[1:]:
                    memb_idx = member.get("indices", []) if isinstance(member, dict) else []
                    if memb_idx:
                        self.diagnostics.error("E032",
                            "EQUIVALENCE with array-element + substring offsets not supported")
                        raise NotImplementedError(
                            "EQUIVALENCE with array-element + substring offsets not supported")
        body_stmts[:] = [s for s in body_stmts
                         if not (isinstance(s, CppVarDecl) and s.name.lower() in aliased_names)]

        # Find position after the last CppVarDecl
        insert_pos = 0
        for i, s in enumerate(body_stmts):
            if isinstance(s, CppVarDecl):
                insert_pos = i + 1

        alias_stmts: List[CppStatement] = []
        emitted_aliases: set = set()  # track already-emitted alias names
        for group in equiv_groups:
            if len(group) < 2:
                continue
            primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
            primary_idx = group[0].get("indices", []) if isinstance(group[0], dict) else []
            primary_low = primary.lower()
            if not primary:
                continue
            # Determine the actual C++ variable name: always lowercase
            primary_name = primary_low
            for member in group[1:]:
                mname = member.get("name", "") if isinstance(member, dict) else ""
                member_idx = member.get("indices", []) if isinstance(member, dict) else []
                if not mname:
                    continue
                mlow = mname.lower()
                # Skip if this alias name was already emitted by another group
                if mlow in emitted_aliases:
                    continue
                emitted_aliases.add(mlow)
                # Look up type
                mtype = declared.get(mlow)
                if mtype is None:
                    mtype = CppFundamentalType("f2c_integer", self.int_width)
                cpp_typename = CppFundamentalType(
                    name=_cpp_type_name(mtype),
                    size=mtype.size if hasattr(mtype, 'size') else self.int_width,
                )
                cpp_name = cpp_typename.name
                # Check if alias variable is an array (has dimensions)
                alias_sym = self.symtab.lookup(mlow)
                alias_is_arr = alias_sym and alias_sym.is_array
                alias_dims = (alias_sym.dimensions if alias_sym else None)
                # Check if primary is an array (has COMMON dims or symtab array).
                prim_sym2 = self.symtab.lookup(primary_low)
                prim_is_arr = prim_sym2 and (prim_sym2.is_array or primary_low in self._common_member_dims)
                # If both primary and member have element indices, compute offset
                # and emit a non-owning arr view alias for array access.
                if primary_idx and member_idx and alias_is_arr and alias_dims:
                    alias_dim_strs = []
                    for d in alias_dims:
                        ds = str(d[-1]).lower() if isinstance(d, list) else str(d).lower()
                        alias_dim_strs.append(ds)
                    if prim_is_arr:
                        # Use .data() for safe element pointer access regardless of array rank
                        p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else self._expr_str(primary_idx[0]) or "1"
                        m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else self._expr_str(member_idx[0]) or "1"
                        alias_text = (f"f2c::arr<{cpp_name}, {len(alias_dim_strs)}> {mlow}"
                                      f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>(&{primary_name}) + ({p0} - {m0}) * static_cast<int>(sizeof({cpp_name}))), "
                                      f"std::array<int, {len(alias_dim_strs)}>{{{', '.join(alias_dim_strs)}}});")
                    else:
                        p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else self._expr_str(primary_idx[0]) or "1"
                        m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else self._expr_str(member_idx[0]) or "1"
                        alias_text = (f"f2c::arr<{cpp_name}, {len(alias_dim_strs)}> {mlow}"
                                      f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>(&{primary_name}) + {p0} - {m0}), "
                                      f"std::array<int, {len(alias_dim_strs)}>{{{', '.join(alias_dim_strs)}}});")
                elif primary_idx and member_idx and alias_is_arr:
                    p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else self._expr_str(primary_idx[0]) or "1"
                    m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else self._expr_str(member_idx[0]) or "1"
                    alias_text = f"{cpp_name}* {mlow} = &{primary_name}(({p0} - {m0}) + 1);"
                elif primary_idx and member_idx:
                    p0 = str(primary_idx[0]) if not isinstance(primary_idx[0], dict) else self._expr_str(primary_idx[0]) or "1"
                    m0 = str(member_idx[0]) if not isinstance(member_idx[0], dict) else self._expr_str(member_idx[0]) or "1"
                    alias_text = f"{cpp_name}* {mlow} = &{primary_name}(({p0} - {m0}) + 1);"
                else:
                    # If the alias variable has array dimensions, emit an
                    # f2c::arr_view so that nums(i) bracket access works.
                    if alias_is_arr and alias_dims:
                        dim_strs = []
                        for d in alias_dims:
                            if isinstance(d, list):
                                lo, hi = d[0], d[-1] if len(d) >= 2 else (1, d[0])
                                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                                    dim_strs.append(str(int(hi) - int(lo) + 1))
                                elif isinstance(hi, (int, float)):
                                    dim_strs.append(str(int(hi)))
                                else:
                                    dim_strs.append(str(hi).lower())
                            elif isinstance(d, (int, float)):
                                dim_strs.append(str(int(d)))
                            else:
                                dim_strs.append(self._dim_to_str(d).lower())
                        dim_args = ", ".join(dim_strs)
                        rank = len(dim_strs)
                        if prim_is_arr:
                            alias_text = (f"f2c::arr_view<{cpp_name}, {rank}> {mlow}"
                                          f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>({primary_name}.data())), "
                                          f"std::array<int, {rank}>{{{dim_args}}});")
                        else:
                            alias_text = (f"f2c::arr_view<{cpp_name}, {rank}> {mlow}"
                                          f"(reinterpret_cast<{cpp_name}*>(reinterpret_cast<char*>(&{primary_name})), "
                                          f"std::array<int, {rank}>{{{dim_args}}});")
                    elif (primary_low, mlow) in char_equiv_groups:
                        prim_type = declared.get(primary_low)
                        alias_type = declared.get(mlow)
                        # Compute buffer offsets for substring EQUIVALENCE
                        # like EQUIVALENCE(s1(1:1), s2(2:2)).
                        # Collect all members' substr_start values for this group.
                        all_starts = []
                        p_ss = None
                        if isinstance(group[0], dict):
                            ss = group[0].get("substr_start")
                            if ss and isinstance(ss, dict):
                                p_ss = int(ss.get("value", 1))
                                all_starts.append(p_ss)
                        for gmember in group[1:]:
                            if isinstance(gmember, dict):
                                ss = gmember.get("substr_start")
                                if ss and isinstance(ss, dict):
                                    all_starts.append(int(ss.get("value", 1)))
                        if all_starts:
                            max_ss = max(all_starts)
                            # Each variable's buffer offset = max_ss - substr_start
                            p_off = max_ss - (p_ss or 1)
                            m_ss_raw = member.get("substr_start")
                            m_ss = int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
                            m_off = max_ss - m_ss
                            # Buffer size: max(p_off + prim_len, m_off + m_len) + 1 for safety
                            p_len = prim_type.length if hasattr(prim_type, 'length') else 0
                            m_len = mtype.length if hasattr(mtype, 'length') else 0
                            buf_size = max(p_off + p_len, m_off + m_len) + 1
                            buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                            if not any(buf_name in str(s) for s in alias_stmts):
                                alias_stmts.insert(0, CppExprStmt(
                                    expr=f"char {buf_name}[{buf_size}] = {{}}",
                                    expr_obj=CppRawExpr(text=f"char {buf_name}[{buf_size}] = {{}}"),
                                ))
                            p_name = _cpp_type_name(prim_type)
                            if p_off:
                                alias_text = f"{p_name}& {primary_name} = *reinterpret_cast<{p_name}*>({buf_name} + {p_off});"
                            else:
                                alias_text = f"{p_name}& {primary_name} = *reinterpret_cast<{p_name}*>({buf_name});"
                            alias_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=alias_text)))
                            if m_off:
                                alias_text = f"{cpp_name}& {mlow} = *reinterpret_cast<{cpp_name}*>({buf_name} + {m_off});"
                            else:
                                alias_text = f"{cpp_name}& {mlow} = *reinterpret_cast<{cpp_name}*>({buf_name});"
                        else:
                            max_len = max(prim_type.length if hasattr(prim_type, 'length') else 0,
                                          mtype.length if hasattr(mtype, 'length') else 0)
                            buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                            if not any(buf_name in str(s) for s in alias_stmts):
                                alias_stmts.insert(0, CppExprStmt(
                                    expr=f"char {buf_name}[{max_len}] = {{}}",
                                    expr_obj=CppRawExpr(text=f"char {buf_name}[{max_len}] = {{}}"),
                                ))
                            alias_text = f"{_cpp_type_name(prim_type)}& {primary_name} = *reinterpret_cast<{_cpp_type_name(prim_type)}*>({buf_name});"
                            alias_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=alias_text)))
                            alias_text = f"{cpp_name}& {mlow} = *reinterpret_cast<{cpp_name}*>({buf_name});"
                    else:
                        alias_text = f"{cpp_name}& {mlow} = *reinterpret_cast<{cpp_name}*>(&{primary_name});"
                alias_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=alias_text)))

        # Insert after declarations
        for i, s in enumerate(alias_stmts):
            body_stmts.insert(insert_pos + i, s)

    def _resolve_param_types(self, params: List[CppParam], declared: Dict[str, CppType]):
        """Resolve parameter types from declaration info."""
        for p in params:
            if p.is_void_ptr:
                pname = p.name
                cpp_type = declared.get(pname.lower())
                if cpp_type is None:
                    sym = self.symtab.lookup(pname.lower())
                    if sym and sym.cpp_type:
                        cpp_type = sym.cpp_type
                    else:
                        cpp_type = CppFundamentalType("f2c_real", self.int_width)
                # EXTERNAL params: keep as void* (no typed dereference)
                sym2 = self.symtab.lookup(pname.lower())
                if sym2 and sym2.fortran_type == "EXTERNAL":
                    p.type = CppFundamentalType("void", 0)
                else:
                    p.type = cpp_type
        # Sort: scalars before arrays — ensures typed references exist before
        # array constructors that reference them (e.g. f(n,n) needs n declared).
        params.sort(key=lambda p: isinstance(p.type, CppArrayType))

    def _collect_declared_types(self, stmt: dict, declared: Dict[str, CppType] = None):
        """Collect variable types from a Declaration statement into symtab.

        Uses structured FortranType from JSON when available, falling back
        to legacy flat fields for backward compatibility.

        Skips COMMON-only declarations (they get COMMON refs instead).
        """
        var_type = stmt.get("var_type", "")
        if var_type in ("COMMON",):
            return

        # SAVE-only declaration: mark named variables as SAVE in the symtab.
        if var_type == "SAVE":
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                sym = self.symtab.lookup(vname)
                if sym:
                    sym.is_save = True
                else:
                    # Variable not yet declared; declare with SAVE flag
                    self.symtab.declare(vname, is_save=True,
                        cpp_type=CppFundamentalType("f2c_integer", self.int_width))
            return

        # For PARAMETER-only variables (no preceding type decl), register type
        # so they're in symtab for expression resolution.
        if var_type == "PARAMETER":
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                if not vname or self.symtab.lookup(vname):
                    continue
                first = vname[0] if vname else 'i'
                implicit_type = "INTEGER" if first in 'ijklmn' else "REAL"
                self.symtab.declare(vname,
                    cpp_type=CppFundamentalType("f2c_integer" if first in 'ijklmn' else "f2c_real", self.int_width),
                    fortran_type=implicit_type)
            return

        # Try to use structured FortranType from JSON
        ft_dict = stmt.get("fortran_type")
        if ft_dict and isinstance(ft_dict, dict):
            decl_ft = FortranType.from_dict(ft_dict)
        else:
            # Fallback to legacy flat fields
            kind = stmt.get("kind", 0)
            length = stmt.get("length", 0)
            decl_ft = FortranType.from_decl(var_type, kind, length)

        for vi in stmt.get("variables", []):
            vname = vi.get("name", "").lower()
            dims = vi.get("dimension", [])
            char_len = vi.get("char_len", 0) or stmt.get("length", 0)

            attrs = stmt.get("attributes", [])
            is_save = "SAVE" in attrs
            is_pointer = "POINTER" in attrs

            # Use per-variable FortranType if available, else declaration-level
            vi_ft_dict = vi.get("fortran_type")
            # Check declaration-level dimensions (e.g. integer, dimension(3) :: x
            # puts dimensions at declaration level, not on the variable itself)
            decl_dims = stmt.get("dimension", [])
            if vi_ft_dict and isinstance(vi_ft_dict, dict):
                var_ft = FortranType.from_dict(vi_ft_dict)
                # If the per-variable type lacks array info but the declaration
                # has dimensions or an ArrayType, prefer the declaration-level type.
                if decl_dims and isinstance(decl_ft, ArrayType) and not isinstance(var_ft, ArrayType):
                    var_ft = decl_ft
            elif (dims or decl_dims) and not var_type:
                # DIMENSION-only declaration: check if variable already has a type
                # from a prior declaration, then preserve it as an array type.
                actual_dims = dims or decl_dims
                prior_type = None
                sym = self.symtab.lookup(vname)
                if sym and sym.fortran_type:
                    prior_type = sym.fortran_type
                if prior_type:
                    element_ft = FortranType.from_decl(prior_type, 0, 0)
                    var_ft = ArrayType(
                        base=element_ft.base if hasattr(element_ft, 'base') else "INTEGER",
                        is_array=True, dimensions=actual_dims,
                        element_type=element_ft)
                else:
                    base = "INTEGER" if vname[0] in 'ijklmn' else "REAL"
                    var_ft = ArrayType(base=base, is_array=True, dimensions=actual_dims,
                                      element_type=ScalarType(base=base))
            else:
                var_ft = decl_ft

            cpp_type = fortran_to_cpp_type(var_ft, flags=self._type_flags)

            # If a variable shares a name with a known intrinsic (e.g.
            # DOUBLE PRECISION ACOS / Y = ACOS(X)), set cpp_name so call
            # context can use the intrinsic mapping.
            from src.ast_nodes import FORTRAN_INTRINSIC_TO_C
            intr_cpp_name = FORTRAN_INTRINSIC_TO_C.get(vname.upper())

            actual_dims = dims or decl_dims
            self.symtab.declare(vname, cpp_type=cpp_type, fortran_type=var_type,
                               is_array=bool(actual_dims), dimensions=actual_dims,
                               is_save=is_save, is_pointer=is_pointer, char_len=char_len,
                               cpp_name=intr_cpp_name or "")
            if declared is not None:
                declared[vname] = cpp_type

    def _transform_function(self, unit: dict,
                             contained_subs: List[dict] = None) -> CppFunction:
        """Transform a Fortran FUNCTION into a CppFunction."""
        name = unit.get("name", "").lower()
        self._current_func_name = name
        self.symtab.enter_scope(name)

        params = self._transform_params(unit.get("params", []))
        for p in params:
            self.symtab.declare(p.name, is_parameter=True)
        ret_type_str = unit.get("return_type", "INTEGER")
        ret_ft = FortranType.from_decl(ret_type_str, kind=unit.get("return_kind", 0), length=0)
        ret_type = fortran_to_cpp_type(ret_ft, flags=self._type_flags)

        self._prepopulate_contained_names(contained_subs)
        body_stmts, declared, _early = self._transform_unit_body(unit)

        # Prepend CONTAINS subprograms as lambdas — insert AFTER all variable
        # declarations so parent scope variables are visible to [&] capture.
        if contained_subs:
            cont_lambdas = self._transform_contained_subs_as_lambdas(contained_subs, name)
            insert_at = 0
            for i, s in enumerate(body_stmts):
                if isinstance(s, CppVarDecl):
                    insert_at = i + 1
            body_stmts = body_stmts[:insert_at] + cont_lambdas + body_stmts[insert_at:]

        # Add function name as local variable for return value
        func_var_name = name.lower()
        if func_var_name not in declared:
            declared[func_var_name] = ret_type
            body_stmts.insert(0, CppVarDecl(name=func_var_name, type=ret_type))

        # Add RESULT variable if this function uses RESULT(result_name)
        result_name = unit.get("result_name", "")
        if result_name and result_name.lower() not in declared:
            declared[result_name.lower()] = ret_type
            body_stmts.insert(0, CppVarDecl(name=result_name, type=ret_type))

        self._resolve_param_types(params, declared)

        self._add_hidden_char_len_params(params)

        params = self._pad_params_to_max_call(name, params)

        self.symtab.exit_scope()
        return CppFunction(
            name=f"{name}_",
            return_type=ret_type,
            params=params,
            body=body_stmts,
            early_decls=_early,
        )

    def _transform_params(self, params: list) -> List[CppParam]:
        """Transform Fortran parameter list to CppParam list."""
        result = []
        used_names = set()
        for p in params:
            if isinstance(p, dict):
                pname = p.get("name", "")
            else:
                pname = str(p)

            if not pname or pname == "*":
                continue

            # Lowercase and deduplicate
            base = pname.lower()
            final_name = base
            if base in used_names:
                i = 1
                while f"{base}{i}" in used_names:
                    i += 1
                final_name = f"{base}{i}"
            used_names.add(final_name)

            result.append(CppParam(
                name=final_name,
                type=CppFundamentalType("void", 0),
                is_void_ptr=True,
            ))
        return result

    # ═══════════════════════════════════════════════════════════════
    # Statement transformation
    # ═══════════════════════════════════════════════════════════════

    def _transform_statement(self, stmt: dict, declared_vars: dict
                             ) -> Optional[List[CppStatement]]:
        """Transform a single Fortran AST statement.

        Returns a list of CppStatements (possibly empty) or None
        if the statement type is not yet handled.
        """
        if not isinstance(stmt, dict):
            return None

        tt = stmt.get("__type__", "")

        if tt == "Declaration":
            return self._transform_declaration(stmt, declared_vars)
        elif tt == "Assignment":
            return self._transform_assignment(stmt)
        elif tt == "Call":
            return self._transform_call(stmt)
        elif tt == "IfBlock":
            return self._transform_if(stmt)
        elif tt == "DoLoop":
            return self._transform_do(stmt)
        elif tt == "ArithmeticIf":
            return self._transform_arithmetic_if(stmt)
        elif tt == "ComputedGoto":
            return self._transform_computed_goto(stmt)
        elif tt == "SelectCase":
            return self._transform_select_case(stmt)
        elif tt == "WhereConstruct":
            return self._transform_where(stmt)
        elif tt == "ForallConstruct":
            return self._transform_forall(stmt)
        elif tt == "Goto":
            return self._transform_goto(stmt)
        elif tt == "Return":
            return self._transform_return(stmt)
        elif tt == "Stop":
            return self._transform_stop(stmt)
        elif tt == "IoStatement":
            return self._transform_io(stmt)
        elif tt == "Format":
            return None
        elif tt == "DataStmt":
            return self._transform_data(stmt)  # handled in pre-pass
        elif tt == "Continue":
            return None
        elif tt == "Equivalence":
            return None  # Handled in the pre-pass (_collect_equiv_info)
        elif tt in ("Entry", "Interface", "UseStmt"):
            return None  # Handled separately or not supported
        elif tt == "NullifyStmt":
            return self._transform_nullify(stmt)
        elif tt == "Allocate":
            return self._transform_allocate(stmt)
        elif tt == "Deallocate":
            return self._transform_deallocate(stmt)
        elif tt == "PointerAssignment":
            return self._transform_pointer_assignment(stmt)
        elif tt == "StructureDeclaration":
            return None  # Handled in header emission
        elif tt == "PointerStmt":
            return self._transform_pointer_stmt(stmt)
        elif tt == "TypeDeclaration":
            return None  # Handled in header emission

        # EXIT/CYCLE are ASTNode with specific node_type values
        # (parser doesn't give them distinct __type__)
        if tt == "ASTNode":
            nt = stmt.get("node_type", 0)
            loop_name = stmt.get("loop_name", "")
            if nt == 21:  # EXIT
                if loop_name:
                    return [CppExprStmt(expr_obj=CppRawExpr(text=f"goto {loop_name}_break"))]
                return [CppExprStmt(expr_obj=CppRawExpr(text="break"))]
            if nt == 20:  # CYCLE
                if loop_name:
                    return [CppExprStmt(expr_obj=CppRawExpr(text=f"goto {loop_name}_continue"))]
                return [CppExprStmt(expr_obj=CppRawExpr(text="continue"))]
            return None

        # Knowingly skipped types: return empty list (not None) to indicate
        # "handled by skipping" vs None which means "truly unhandled".
        if tt in ("Format", "Continue", "Interface", "UseStmt", "Equivalence",
                  "StructureDeclaration", "TypeDeclaration"):
            return []
        # DataStmt is handled in a pre-pass; skip here.
        if tt == "DataStmt":
            return []

        return None

    # ═══════════════════════════════════════════════════════════════
    # Declaration transformation
    # ═══════════════════════════════════════════════════════════════

    def _transform_declaration(self, stmt: dict, declared_vars: dict
                               ) -> Optional[List[CppStatement]]:
        """Transform a Declaration statement into CppVarDecl(s)."""
        var_type = stmt.get("var_type", "")

        # COMMON declarations are handled separately by _build_common_block
        if var_type == "COMMON":
            return None

        kind = stmt.get("kind", 0)
        length = stmt.get("length", 0)
        variables = stmt.get("variables", [])
        attributes = stmt.get("attributes", [])
        is_save = "SAVE" in attributes

        # Handle meta-types that should be skipped
        if var_type in ("IMPLICIT", "EXTERNAL", "NAMELIST", "SAVE", ""):
            return None

        # PARAMETER: emit as static constexpr so they can be used in array dimensions
        if var_type == "PARAMETER":
            stmts = []
            for vi in variables:
                vname = vi.get("name", "").lower()
                init_val = vi.get("initial_value", None)
                init_str = None
                if init_val is not None:
                    e = self._transform_expr(init_val)
                    if e:
                        init_str = e.render()
                    else:
                        init_str = self._expr_str(init_val)
                if init_str:
                    # Get type from symtab (set by preceding type declaration)
                    sym = self.symtab.lookup(vname)
                    cpp_type = None
                    if sym and sym.cpp_type:
                        cpp_type = sym.cpp_type
                    if cpp_type is None:
                        cpp_type = CppFundamentalType("f2c_integer", self.int_width)
                    stmts.append(CppVarDecl(
                        name=_safe_ident(vname),
                        type=cpp_type,
                        init=init_str,
                        is_const=True,
                        is_static=True,
                    ))
                    declared_vars[vname] = cpp_type
            return stmts if stmts else None

        # PARAMETER: emit as static constexpr for use in array dimensions
        if var_type == "PARAMETER":
            stmts = []
            for vi in variables:
                vname = vi.get("name", "").lower()
                init_val = vi.get("initial_value", None)
                init_str = None
                if init_val is not None:
                    e = self._transform_expr(init_val)
                    if e:
                        init_str = e.render()
                    else:
                        init_str = self._expr_str(init_val)
                if init_str:
                    sym = self.symtab.lookup(vname)
                    cpp_type = None
                    if sym and sym.cpp_type:
                        cpp_type = sym.cpp_type
                    if cpp_type is None:
                        cpp_type = CppFundamentalType("f2c_integer", self.int_width)
                    stmts.append(CppVarDecl(
                        name=_safe_ident(vname),
                        type=cpp_type,
                        init=init_str,
                        is_const=True,
                        is_static=True,
                    ))
                    declared_vars[vname] = cpp_type
            return stmts if stmts else None

        stmts = []
        for vi in variables:
            vname = vi.get("name", "").lower()
            sym = self.symtab.lookup(vname)
            if sym and (sym.is_parameter or sym.is_common):
                continue
            init_val = vi.get("initial_value", None)

            # Get type from symbol table (populated by _collect_declared_types)
            sym = self.symtab.lookup(vname)
            cpp_type = sym.cpp_type if (sym and sym.cpp_type) else CppFundamentalType("f2c_real", self.int_width)

            # Implicit SAVE: variables with initial_value in declaration are
            # implicitly SAVE'd in Fortran (the old generator uses the same rule).
            # Also check symtab for SAVE flag set by a separate SAVE declaration.
            sym_save = sym.is_save if sym else False
            var_is_save = is_save or sym_save or (init_val is not None)

            init_str = None
            if init_val is not None:
                # HOLLERITH literal assigned to CHARACTER variable: extract
                # plain text (no hollerith<N> wrapping) so it assigns as a
                # C++ string literal directly.
                if isinstance(cpp_type, CppStringType) and isinstance(init_val, dict) and init_val.get("lit_type") == "HOLLERITH":
                    raw = str(init_val.get("value", ""))
                    import re
                    m = re.match(r'(\d+)[Hh](.*)', raw)
                    if m:
                        text = m.group(2)
                        init_str = f'"{text}"'
                    else:
                        init_str = f'"{raw}"'
                else:
                    e = self._transform_expr(init_val)
                    if e is not None:
                        init_str = e.render()
                    else:
                        init_str = "{}"

            safe_name = _safe_ident(vname)

            # For array types with a scalar initial value, emit the declaration
            # with the dimension constructor (no init), then add a separate
            # assignment statement to fill all elements.
            # For SAVE'd arrays, wrap the assignment in a one-time guard
            # so it doesn't re-initialize on every function call.
            is_array_type = isinstance(cpp_type, CppArrayType)
            if init_str is not None and is_array_type:
                decl = CppVarDecl(
                    name=safe_name,
                    type=cpp_type,
                    init=None,
                    is_static=var_is_save,
                )
                stmts.append(decl)
                if var_is_save:
                    guard_var = f"_f2c_init_{safe_name}"
                    guard_decl = CppVarDecl(name=guard_var, type=CppFundamentalType("bool", 1), init="false", is_static=True)
                    assign_stmt = CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name} = {init_str}"))
                    guard_if = CppIf(cond_obj=CppRawExpr(text=f"!{guard_var}"), then_body=[assign_stmt])
                    guard_set = CppExprStmt(expr_obj=CppRawExpr(text=f"{guard_var} = true"))
                    stmts.append(CppCompound(stmts=[guard_decl, guard_if, guard_set]))
                else:
                    stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{safe_name} = {init_str}")))
            else:
                decl = CppVarDecl(
                    name=safe_name,
                    type=cpp_type,
                    init=init_str,
                    is_static=var_is_save,
                )
                stmts.append(decl)
            declared_vars[vname.lower()] = cpp_type

        return stmts if stmts else None

    def _dim_to_str(self, dim) -> str:
        """Convert a dimension bound (int, list, or str) to a string expression."""
        if isinstance(dim, list):
            if len(dim) == 2:
                lo = self._dim_to_str(dim[0])
                hi = self._dim_to_str(dim[1])
                # Handle assumed-size (*) or colon (:) dimensions
                if lo in ("*", ":") or hi in ("*", ":"):
                    return "0"  # unknown size, use 0 as placeholder
                return f"({hi} - {lo} + 1)"
            return self._dim_to_str(dim[0]) if dim else "1"
        if isinstance(dim, int):
            return str(dim)
        if dim in ("*", ":"):
            return "0"  # assumed-size dimension
        return str(dim)

    # ═══════════════════════════════════════════════════════════════
    # Expression transformation
    # ═══════════════════════════════════════════════════════════════

    def _expr_str(self, node) -> Optional[str]:
        """Transform an expression node to C++ text string.

        Bridge method: calls _transform_expr and renders the result.
        Migrate callers to _transform_expr + .render() gradually."""
        e = self._transform_expr(node)
        return e.render() if e is not None else None

    def _transform_expr(self, node) -> Optional[CppExpression]:
        """Transform an expression node to a CppExpression.

        Propagates ``resolved_type`` from semantic analysis into
        the expression object for type-aware code generation.
        """
        if node is None or not isinstance(node, dict):
            return None

        ntype = node.get("__type__", "")
        rt = node.get("resolved_type", "")

        expr = None
        if ntype == "Literal":
            expr = self._transform_literal(node)
        elif ntype == "Identifier":
            expr = CppVariableRef(name=node.get("name", "").lower())
        elif ntype == "BinaryOp":
            expr = self._transform_binary_op(node)
        elif ntype == "UnaryOp":
            expr = self._transform_unary_op(node)
        elif ntype == "ArrayRef":
            expr = self._transform_array_ref(node)
        elif ntype == "FunctionCall":
            expr = self._transform_func_call(node)
        elif ntype == "ArrayConstructor":
            expr = self._transform_array_constructor(node)
        elif ntype == "StringConcat":
            expr = self._transform_string_concat(node)

        if expr is not None and rt:
            expr.resolved_type = rt
        return expr

    def _transform_literal(self, node) -> Optional[CppExpression]:
        """Transform a Fortran literal to a CppExpression."""
        if not isinstance(node, dict):
            if isinstance(node, (int, float)):
                return CppLiteral(value=str(node), lit_type="INTEGER")
            return CppRawExpr(text=str(node)) if node is not None else None

        lit_type = node.get("lit_type", "INTEGER")
        value = node.get("value", "")

        if lit_type == "INTEGER":
            return CppLiteral(value=str(value), lit_type="INTEGER")
        elif lit_type in ("REAL", "DOUBLE"):
            v = str(value)
            if "." not in v and "e" not in v and "E" not in v:
                v += ".0"
            return CppLiteral(value=v, lit_type="REAL")
        elif lit_type == "COMPLEX":
            if isinstance(value, list) and len(value) >= 2:
                # Parts may be Literal nodes (real/complex immediate values) or
                # Identifier nodes (PARAMETER references like (three, four)).
                # Use _transform_expr for both cases.
                real_e = self._transform_expr(value[0])
                imag_e = self._transform_expr(value[1])
                real_s = real_e.render() if real_e else "0"
                imag_s = imag_e.render() if imag_e else "0"
                return CppRawExpr(text=f"f2c_complex({real_s}, {imag_s})")
            return CppRawExpr(text=f"f2c_complex({value})")
        elif lit_type == "LOGICAL":
            v = str(value).upper()
            val = "true" if v in (".TRUE.", ".T.", "T", "TRUE") else "false"
            return CppLiteral(value=val, lit_type="LOGICAL")
        elif lit_type == "CHARACTER":
            s = str(value)
            # Remove outer quotes precisely (not strip — that removes ALL leading/trailing
            # occurrences, corrupting content like 'i\''l' → i\''l → i\\''l).
            if s.startswith("'") and s.endswith("'"):
                s = s[1:-1]
                s = s.replace("''", "'")  # Fortran '' → '
            elif s.startswith('"') and s.endswith('"'):
                s = s[1:-1]
                s = s.replace('""', '"')  # Fortran "" → "
            # Escape backslash and double-quote for C++ string literal
            s = s.replace("\\", "\\\\").replace('"', '\\"')
            return CppStringLiteral(value=f'"{s}"')
        elif lit_type == "HOLLERITH":
            val_str = str(value)
            import re
            m = re.match(r'(\d+)[Hh](.*)', val_str)
            if m:
                text = m.group(2)
                return CppRawExpr(text=f'f2c::hollerith<f2c_integer>("{text}")')
            return CppRawExpr(text=f'f2c::hollerith<f2c_integer>("{val_str}")')
        return CppRawExpr(text=str(value))

    def _transform_binary_op(self, node: dict) -> Optional[CppExpression]:
        """Transform a binary operation to a CppBinaryOp."""
        left = self._transform_expr(node.get("left"))
        right = self._transform_expr(node.get("right"))
        op = node.get("op", "").upper()

        if left is None or right is None:
            return None

        op_map = {
            "+": " + ", "-": " - ", "*": " * ", "/": " / ",
            ".EQ.": " == ", ".NE.": " != ", ".LT.": " < ", ".LE.": " <= ",
            ".GT.": " > ", ".GE.": " >= ",
            ".AND.": " && ", ".OR.": " || ",
            ".NOT.": "!",
            "==": " == ", "/=": " != ",
            "<": " < ", "<=": " <= ", ">": " > ", ">=": " >= ",
            "EQV.": " == ", ".NEQV.": " != ",
            ".EQV.": " == ", ".NEQV.": " != ",
        }

        # Special handling for power (**)
        if op == "**":
            # Check if right operand is an integer literal → use pow_int for
            # element-wise array power. Otherwise use f2c::pow for scalars.
            right_node = node.get("right", {})
            is_int_power = (
                isinstance(right_node, dict)
                and right_node.get("__type__") == "Literal"
                and right_node.get("lit_type") == "INTEGER"
            )
            if is_int_power:
                pow_fn = "f2c::pow_int"
            else:
                pow_fn = "f2c::pow"
            return CppRawExpr(text=f"{pow_fn}({left.render()}, {right.render()})")
        # String concatenation (//) maps to + for f2c::fstring
        # When both operands are CHARACTER literals (rendered as C string
        # literals), "x" + "Y" is invalid C++ (pointer arithmetic). Wrap
        # the left in std::string() to get proper concatenation.
        if op == "//":
            left_s = left.render()
            right_s = right.render()
            if isinstance(left, CppStringLiteral) and isinstance(right, CppStringLiteral):
                return CppRawExpr(text=f"(std::string({left_s}) + {right_s})")
            return CppRawExpr(text=f"({left_s} + {right_s})")

        cpp_op = op_map.get(op)
        if cpp_op is None:
            return None

        return CppBinaryOp(left=left, op=cpp_op, right=right)

    def _transform_unary_op(self, node: dict) -> Optional[CppExpression]:
        """Transform a unary operation to a CppUnaryOp."""
        operand = self._transform_expr(node.get("operand"))
        op = node.get("op", "").upper()
        if operand is None:
            return None
        if op == "-":
            return CppUnaryOp(op="-", operand=operand)
        if op == ".NOT.":
            return CppUnaryOp(op="!", operand=operand)
        if op == "+":
            return CppUnaryOp(op="+", operand=operand)
        return None

    def _transform_array_ref(self, node: dict) -> Optional[CppExpression]:
        """Transform an array reference ``A(i, j)`` or substring ``S(i:j)``."""
        name = _safe_ident(node.get("name", "").lower())
        indices = node.get("indices", [])

        # Check if this is a substring reference (range index on CHARACTER var)
        v_sym = self.symtab.lookup(name)
        is_char_var = v_sym is not None and isinstance(v_sym.cpp_type, CppStringType)

        if is_char_var:
            # Substring: S(i:j) → s.substr(i, j)
            # f2c::fstring::substr(i, j) uses 1-based inclusive Fortran convention.
            if indices and isinstance(indices[0], list) and len(indices[0]) == 2:
                # Range syntax: S(i:j) where i:j is a range index
                lo = self._expr_str(indices[0][0])
                hi = self._expr_str(indices[0][1])
            elif len(indices) == 2:
                # Flat indices: S(:5) → S(1, 5) where 1 and 5 are separate indices
                lo = self._expr_str(indices[0])
                hi = self._expr_str(indices[1])
            else:
                lo = hi = None
            if lo and hi:
                return CppRawExpr(text=f"{name}.substr({lo}, {hi})")
            # Fall back to array form if expression transform fails
            idx_strs = []
            for idx in indices:
                s = self._expr_str(idx)
                idx_strs.append(s or "?")
            return CppRawExpr(text=f"{name}({', '.join(idx_strs)})")
        else:
            # Normal array reference: A(i, j) → a(i, j)
            idx_strs = []
            for idx in indices:
                if isinstance(idx, list):
                    # Range index for non-CHAR var — emit as two args
                    lo = self._expr_str(idx[0])
                    hi = self._expr_str(idx[1])
                    idx_strs.append(f"{lo or '?'}, {hi or '?'}")
                else:
                    s = self._expr_str(idx)
                    idx_strs.append(s or "?")
            return CppRawExpr(text=f"{name}({', '.join(idx_strs)})")

    def _transform_func_call(self, node: dict) -> Optional[CppExpression]:
        """Transform a function call to C++ expression.
        All name resolution goes through symtab."""
        name = node.get("name", "")
        args = node.get("args", [])
        low = name.lower()

        arg_strs = []
        for a in args:
            s = self._expr_str(a)
            if s is None:
                return None
            arg_strs.append(s)

        sym = self.symtab.lookup(name)

        # Intrinsic check first — a variable may share a name with an intrinsic
        # (e.g. DOUBLE PRECISION ACOS / Y = ACOS(X)), and the call context
        # should win over the variable declaration.
        if sym and sym.sym_type == "INTRINSIC":
            c_name = sym.cpp_name or f"f2c::{low}"
            return CppRawExpr(text=f"{c_name}({', '.join(arg_strs)})")

        # Contained subprograms (lambdas) expect void* ABI — wrap each arg.
        is_contained = low in self._contained_lambda_names

        # Variable may shadow intrinsic (e.g. DOUBLE PRECISION ACOS / Y = ACOS(X)).
        # The symtab already has the intrinsic cpp_name set by _collect_declared_types.
        if sym and sym.sym_type == "VARIABLE" and sym.cpp_name:
            return CppRawExpr(text=f"{sym.cpp_name}({', '.join(arg_strs)})")

        if sym and sym.sym_type in ("SUBROUTINE", "FUNCTION"):
            if is_contained:
                wrapped = [f"f2c_arg({s})" for s in arg_strs]
                return CppRawExpr(text=f"{low}({', '.join(wrapped)})")
            return CppRawExpr(text=f"{low}_({', '.join(arg_strs)})")

        if sym and sym.sym_type == "VARIABLE":
            if is_contained:
                wrapped = [f"f2c_arg({s})" for s in arg_strs]
                return CppRawExpr(text=f"{low}({', '.join(wrapped)})")
            return CppRawExpr(text=f"{low}({', '.join(arg_strs)})")

        if node.get("is_intrinsic", False):
            c_name = sym.cpp_name if sym else f"f2c::{low}"
            return CppRawExpr(text=f"{c_name}({', '.join(arg_strs)})")

        if is_contained:
            wrapped = [f"f2c_arg({s})" for s in arg_strs]
            return CppRawExpr(text=f"{low}({', '.join(wrapped)})")
        return CppRawExpr(text=f"{low}_({', '.join(arg_strs)})")

    # ═══════════════════════════════════════════════════════════════
    # Assignment
    # ═══════════════════════════════════════════════════════════════

    def _replace_range_indices(self, node, loop_var: str):
        """Replace range indices in ArrayRef AST nodes with a scalar loop variable.
        
        Returns a modified (shallow-copied) dict tree for re-transformation with
        the loop variable instead of Fortran array section ranges.
        """
        if isinstance(node, dict):
            updated = dict(node)
            if node.get("__type__") == "ArrayRef":
                indices = node.get("indices", [])
                if indices and all(isinstance(idx, list) for idx in indices):
                    updated["indices"] = [{"__type__": "Identifier", "name": loop_var}]
            for key, val in list(updated.items()):
                if isinstance(val, (dict, list)):
                    updated[key] = self._replace_range_indices(val, loop_var)
            return updated
        elif isinstance(node, list):
            return [self._replace_range_indices(item, loop_var) for item in node]
        return node

    def _transform_assignment(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform an assignment ``a = b``.

        Handles substring assignment ``s(i:j) = 'abc'`` → ``s.write_substr(i, j, "abc", 3)``.
        Handles array sections ``a(2:4) = b(2:4) * 2`` → for-loop with element-wise access.
        """
        target_node = stmt.get("target")
        value_node = stmt.get("value")

        # Array section target (range indices) — generate a for-loop
        if isinstance(target_node, dict) and target_node.get("__type__") == "ArrayRef":
            indices = target_node.get("indices", [])
            if indices and all(isinstance(idx, list) for idx in indices):
                name = target_node.get("name", "")
                # Full array range like a(:) or a(1:N) with ArrayConstructor RHS → direct assign
                val_is_ctor = (isinstance(value_node, dict)
                               and value_node.get("__type__") == "ArrayConstructor")
                if val_is_ctor:
                    val = self._expr_str(value_node)
                    if name and val is not None:
                        return [CppExprStmt(expr_obj=CppRawExpr(text=f"{name} = {val}"))]
                # Check if value also has range indices (array section RHS).
                # If not, the loop would try to assign an fstring to a char —
                # use write_substr instead for char vars.
                val_has_range = (isinstance(value_node, dict)
                                 and value_node.get("__type__") == "ArrayRef"
                                 and any(isinstance(idx, list) for idx in value_node.get("indices", [])))
                # For character substring assignment where RHS is scalar (no range),
                # fall through to write_substr (Path 2 below).
                if not val_has_range:
                    v_sym = self.symtab.lookup(name)
                    is_char_var = v_sym is not None and isinstance(v_sym.cpp_type, CppStringType)
                    if is_char_var:
                        pass  # fall through to substring assignment below
                    else:
                        # Numeric array section with scalar RHS — generate loop
                        lo_expr = self._expr_str(indices[0][0])
                        hi_expr = self._expr_str(indices[0][1])
                        if lo_expr and hi_expr and name:
                            loop_var = f"_f2c_s{self._cat_counter}"
                            self._cat_counter += 1
                            new_target = self._replace_range_indices(target_node, loop_var)
                            new_target_str = self._expr_str(new_target)
                            val_str = self._expr_str(value_node)
                            if new_target_str and val_str is not None:
                                body = [CppExprStmt(
                                    expr=f"{new_target_str} = {val_str}",
                                    expr_obj=CppRawExpr(text=f"{new_target_str} = {val_str}"))]
                                init = f"f2c_integer {loop_var} = {lo_expr}"
                                cond = f"{loop_var} <= {hi_expr}"
                                incr = f"++{loop_var}"
                                return [CppFor(init=init, cond_obj=CppRawExpr(text=cond), incr=incr, body=body)]
                else:
                    # Both sides have range indices — generate element-wise loop
                    lo_expr = self._expr_str(indices[0][0])
                    hi_expr = self._expr_str(indices[0][1])
                    if lo_expr and hi_expr and name:
                        loop_var = f"_f2c_s{self._cat_counter}"
                        self._cat_counter += 1
                        new_target = self._replace_range_indices(target_node, loop_var)
                        new_value = self._replace_range_indices(value_node, loop_var)
                        new_target_str = self._expr_str(new_target)
                        new_val_str = self._expr_str(new_value)
                        if new_target_str and new_val_str is not None:
                            body = [CppExprStmt(
                                expr=f"{new_target_str} = {new_val_str}",
                                expr_obj=CppRawExpr(text=f"{new_target_str} = {new_val_str}"))]
                            init = f"f2c_integer {loop_var} = {lo_expr}"
                            cond = f"{loop_var} <= {hi_expr}"
                            incr = f"++{loop_var}"
                            return [CppFor(init=init, cond_obj=CppRawExpr(text=cond), incr=incr, body=body)]

        # Check for substring assignment
        if isinstance(target_node, dict) and target_node.get("__type__") == "ArrayRef":
            name = target_node.get("name", "")
            indices = target_node.get("indices", [])
            v_sym = self.symtab.lookup(name)
            is_char_var = v_sym is not None and isinstance(v_sym.cpp_type, CppStringType)
            if is_char_var and indices and isinstance(indices[0], list) and len(indices[0]) == 2:
                lo = self._expr_str(indices[0][0])
                hi = self._expr_str(indices[0][1])
                if lo and hi:
                    vtype = value_node.get("__type__", "") if isinstance(value_node, dict) else ""
                    if vtype == "Literal" and value_node.get("lit_type") == "CHARACTER":
                        val_raw = str(value_node.get("value", ""))
                        val_inner = val_raw.strip("'") if val_raw.startswith("'") else val_raw.strip('"')
                        if len(val_inner) == 1:
                            c = val_inner
                            if c == "'": c = "\\'"
                            elif c == "\\": c = "\\\\"
                            return [CppExprStmt(
                                expr=f"{name}.write_substr({lo}, {hi}, '{c}')",
                                expr_obj=CppRawExpr(text=f"{name}.write_substr({lo}, {hi}, '{c}')"))]
                        else:
                            return [CppExprStmt(
                                expr=f"{name}.write_substr({lo}, {hi}, \"{val_inner}\", {len(val_inner)})",
                                expr_obj=CppRawExpr(text=f"{name}.write_substr({lo}, {hi}, \"{val_inner}\", {len(val_inner)})"))]
                    elif vtype == "FunctionCall":
                        val = self._expr_str(value_node)
                        if val:
                            return [CppExprStmt(
                                expr=f"{name}.write_substr({lo}, {hi}, ({val}).c_str())",
                                expr_obj=CppRawExpr(text=f"{name}.write_substr({lo}, {hi}, ({val}).c_str())"))]
                    else:
                        val = self._expr_str(value_node)
                        if val:
                            return [CppExprStmt(
                                expr=f"{name}.write_substr({lo}, {hi}, {val})",
                                expr_obj=CppRawExpr(text=f"{name}.write_substr({lo}, {hi}, {val})"))]

        target = self._expr_str(target_node)
        value = self._expr_str(value_node)
        if target is None or value is None:
            return None

        # CHARACTER literal assigned to INTEGER target: pack chars into
        # little-endian integer (Hollerith-like Fortran behavior).
        char_to_int_value = None
        if (isinstance(target_node, dict) and target_node.get("__type__") == "Identifier"
                and isinstance(value_node, dict) and value_node.get("__type__") == "Literal"
                and value_node.get("lit_type") == "CHARACTER"):
            tgt_name = target_node.get("name", "").lower()
            tgt_sym = self.symtab.lookup(tgt_name)
            if tgt_sym and tgt_sym.cpp_type and hasattr(tgt_sym.cpp_type, 'name'):
                tgt_cpp_name = tgt_sym.cpp_type.name
                if "f2c_integer" in tgt_cpp_name:
                    raw = str(value_node.get("value", ""))
                    if raw.startswith("'") and raw.endswith("'"):
                        inner = raw[1:-1].replace("''", "'")
                    elif raw.startswith('"') and raw.endswith('"'):
                        inner = raw[1:-1].replace('""', '"')
                    else:
                        inner = raw
                    int_size = self.int_width
                    chars = inner[:int_size].ljust(int_size, ' ')
                    val = 0
                    for i in range(int_size):
                        val |= ord(chars[i]) << (i * 8)
                    char_to_int_value = str(val)
                    value = char_to_int_value

        # ELEMENTAL function assignment: a = elem_func(b) where a and b are arrays
        elem_loop = self._try_elemental_loop_assignment(target_node, value_node)
        if elem_loop is not None:
            return elem_loop

        # Fix: RESULT (uppercase) from parser → lower-case variable name
        if target == "RESULT":
            target = "result"
        # Build typed expression object (migrating from string bridge)
        target_expr = self._transform_expr(target_node)
        if char_to_int_value is not None:
            value_expr = CppLiteral(value=char_to_int_value, lit_type="INTEGER")
        else:
            value_expr = self._transform_expr(value_node)
        assign_expr = CppRawExpr(text=f"{target} = {value}")
        if target_expr is not None and value_expr is not None:
            assign_expr = CppRawExpr(text=f"{target_expr.render()} = {value_expr.render()}")
        return [CppExprStmt(expr_obj=assign_expr)]

    def _try_elemental_loop_assignment(self, target_node, value_node) -> Optional[List[CppStatement]]:
        """Detect elemental function call with array args and emit a loop.
        
        Handles: a = elem_func(b)  where a and b are arrays.
        Returns the loop statements, or None if not an elemental array assignment.
        """
        if not isinstance(value_node, dict) or value_node.get("__type__") != "FunctionCall":
            return None
        fn_name = value_node.get("name", "").lower()
        if fn_name not in self._elemental_funcs:
            return None
        if not isinstance(target_node, dict) or target_node.get("__type__") != "Identifier":
            return None
        tgt_name = target_node.get("name", "").lower()
        tgt_sym = self.symtab.lookup(tgt_name)
        if not tgt_sym or not tgt_sym.is_array or not tgt_sym.dimensions:
            return None
        # Get array size from the first dimension
        dim = tgt_sym.dimensions[0]
        arr_size = self._expr_str(dim) if isinstance(dim, (int, str)) else self._dim_to_str(dim)
        if not arr_size:
            return None
        # Build the function call expression for the scalar case
        args = value_node.get("args", [])
        elem_loop_var = f"_f2c_el_{self._cat_counter}"
        self._cat_counter += 1
        loop_body_stmts = []
        # Build scalar call args (index array args by loop variable)
        scalar_arg_strs = []
        for a in args:
            if isinstance(a, dict):
                aname = a.get("name", "").lower()
                asym = self.symtab.lookup(aname)
                if asym and asym.is_array:
                    scalar_arg_strs.append(f"&{_safe_ident(aname)}[{elem_loop_var}]")
                else:
                    scalar_arg_strs.append(f"&{_safe_ident(aname)}")
            else:
                scalar_arg_strs.append(f"&{self._expr_str(a)}")
        # Get the ABI name for the scalar function
        abi_name = f"F2C_ABI_PROC({fn_name})"
        loop_body_stmts.append(CppExprStmt(
            expr=f"{tgt_name}[{elem_loop_var}] = {abi_name}({', '.join(scalar_arg_strs)})",
            expr_obj=CppRawExpr(text=f"{tgt_name}[{elem_loop_var}] = {abi_name}({', '.join(scalar_arg_strs)})"),
        ))
        loop_stmt = CppFor(
            init=f"f2c_integer {elem_loop_var} = 0",
            cond_obj=CppRawExpr(text=f"{elem_loop_var} < {arr_size}"),
            incr=f"++{elem_loop_var}",
            body=loop_body_stmts,
        )
        return [loop_stmt]

    # ═══════════════════════════════════════════════════════════════
    # Call statement
    # ═══════════════════════════════════════════════════════════════

    def _transform_call(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a CALL statement."""
        name = stmt.get("name", "")
        args = stmt.get("args", [])
        low = name.lower()

        # Build argument expressions + string fallbacks
        arg_exprs = []
        arg_strs = []
        for a in args:
            s = self._expr_str(a)
            e = self._transform_expr(a)
            if s is None:
                arg_strs.append("/*unhandled*/")
                arg_exprs.append(CppRawExpr(text="/*unhandled*/"))
            else:
                ntype = a.get("__type__", "") if isinstance(a, dict) else ""
                if ntype == "Identifier":
                    aname = a.get("name", "").lower()
                    a_sym = self.symtab.lookup(aname)
                    # EXTERNAL parameter: pass void* directly
                    if a_sym and a_sym.fortran_type == "EXTERNAL":
                        arg_strs.append(f"_p_{aname}")
                        arg_exprs.append(CppRawExpr(text=f"_p_{aname}"))
                    # Known function: pass function address (ABI mangled)
                    elif aname in self._func_def_file or (a_sym and a_sym.sym_type in ("SUBROUTINE", "FUNCTION")):
                        arg_strs.append(f"(void*)F2C_ABI_PROC({aname})")
                        arg_exprs.append(CppRawExpr(text=f"(void*)F2C_ABI_PROC({aname})"))
                    else:
                        arg_strs.append(f"(void*)&{aname}")
                        arg_exprs.append(CppVoidPtrRef(name=aname))
                elif ntype == "ArrayRef":
                    arg_strs.append(f"(void*){s}")
                    arg_exprs.append(CppVoidPtrCast(inner=e) if e else CppRawExpr(text=f"(void*){s}"))
                else:
                    arg_strs.append(f"f2c_arg({s})")
                    arg_exprs.append(CppF2CArg(inner=e) if e else CppRawExpr(text=f"f2c_arg({s})"))

        # Handle character*(*) parameters: insert hidden length arguments
        assumed_idx_list = self._assumed_char_params.get(low, [])
        stmts_before: List[CppStatement] = []
        if assumed_idx_list:
            new_arg_strs = []
            new_arg_exprs = []
            for ai, (a_node, a_str, a_expr) in enumerate(zip(args, arg_strs, arg_exprs)):
                new_arg_strs.append(a_str)
                new_arg_exprs.append(a_expr)
                if ai in assumed_idx_list:
                    ntype = a_node.get("__type__", "") if isinstance(a_node, dict) else ""
                    if ntype == "Identifier":
                        aname = a_node.get("name", "").lower()
                        new_arg_strs[-1] = f"(void*)&{aname}"
                        new_arg_strs.append(f"(f2c_len){aname}.size()")
                        new_arg_exprs.append(CppRawExpr(text=f"(f2c_len){aname}.size()"))
                    else:
                        s_expr = self._expr_str(a_node)
                        if s_expr is None:
                            # Can't create temp var for this arg; emit dummy length
                            new_arg_strs.append("(f2c_len)0")
                            new_arg_exprs.append(CppRawExpr(text="(f2c_len)0"))
                        else:
                            self._cat_counter += 1
                            temp_name = f"_f2c_cat_{self._cat_counter}"
                            stmts_before.append(CppExprStmt(
                                expr=f"auto {temp_name} = {s_expr}",
                                expr_obj=CppRawExpr(text=f"auto {temp_name} = {s_expr}"),
                            ))
                            new_arg_strs[-1] = f"(void*){temp_name}.data()"
                            new_arg_strs.append(f"(f2c_len){temp_name}.size()")
                            new_arg_exprs[-1] = CppRawExpr(text=f"(void*){temp_name}.data()")
                            new_arg_exprs.append(CppRawExpr(text=f"(f2c_len){temp_name}.size()"))
            arg_strs = new_arg_strs
            arg_exprs = new_arg_exprs

        # Pad call args with nullptr if function definition has extra params
        # (from other call sites that pass more arguments).
        expected = self._call_arg_counts.get(low, len(arg_strs))
        if len(arg_strs) < expected:
            extra = expected - len(arg_strs)
            arg_strs.extend(["nullptr"] * extra)
            arg_exprs.extend([CppRawExpr(text="nullptr")] * extra)

        # Truncate args when the callee is defined with fewer formal params
        # than the call site passes (Fortran ignores extras at the ABI level).
        formal_count = self._func_param_count.get(low, -1)
        if formal_count >= 0 and len(arg_strs) > formal_count:
            arg_strs = arg_strs[:formal_count]
            arg_exprs = arg_exprs[:formal_count]

        sym = self.symtab.lookup(name)
        is_intr = stmt.get("is_intrinsic", False) or (sym and sym.sym_type == "INTRINSIC")

        # Handle intrinsic subroutines that are not in symbol table
        # (FLUSH, FREE, GETENV, DATE_AND_TIME, etc. — not declared, but runtime functions exist)
        if low == "flush" and not (sym and sym.sym_type in ("SUBROUTINE", "FUNCTION")):
            call_strs = [f"f2c::flush({self._expr_str(a)})" for a in args if self._expr_str(a)]
            self.symtab.declare_function(low, sym_type="SUBROUTINE")
            return [CppExprStmt(expr_obj=CppRawExpr(text=s)) for s in call_strs]
        if low == "date_and_time" and not (sym and sym.sym_type in ("SUBROUTINE", "FUNCTION")):
            # DATE_AND_TIME takes void* arguments: pass data pointers for strings and arrays
            call_arg_strs = []
            for a in args:
                if isinstance(a, dict) and a.get("__type__") == "Identifier":
                    aname = a.get("name", "").lower()
                    a_sym = self.symtab.lookup(aname)
                    if a_sym and (a_sym.is_array or isinstance(a_sym.cpp_type, CppStringType)):
                        call_arg_strs.append(f"(void*){aname}.data()")
                    else:
                        call_arg_strs.append(f"(void*)&{aname}")
                elif isinstance(a, dict) and a.get("__type__") == "ArrayRef":
                    aname = a.get("name", "").lower()
                    call_arg_strs.append(f"(void*){aname}.data()")
                else:
                    s = self._expr_str(a)
                    call_arg_strs.append(f"(void*){s}" if s else "(void*)nullptr")
            self.symtab.declare_function(low, sym_type="SUBROUTINE")
            call_text = f"f2c::date_and_time({', '.join(call_arg_strs)})"
            return [CppExprStmt(expr_obj=CppRawExpr(text=call_text))]

        # Check if callee is an EXTERNAL function parameter (callback via void*)
        is_external_param = False
        if sym and sym.sym_type == "VARIABLE" and not is_intr:
            # If the name is also a known function/subroutine definition (same or
            # other file), it's a direct call — NOT an external param callback.
            # The analyzer sometimes puts functions as VARIABLE in global_symbols.
            if self._func_def_file.get(low):
                is_external_param = False  # known function — use F2C_ABI_PROC
            else:
                is_external_param = True
        elif sym is None and not is_intr and low not in self._contained_lambda_names:
            if not self._func_def_file.get(low):
                # sym is None + not in func_def_file: this is a native Fortran
                # subroutine/function in another file, NOT an external param callback.
                # External param callbacks always appear in the symtab as VARIABLE type.
                # For CALL statements, F2C_ABI_PROC is the correct path.
                pass  # falls through to normal F2C_ABI_PROC path below

        # Module-qualified call: F2C_ABI_MODULE(mod, name) instead of F2C_ABI_PROC(name)
        mod_name = self._module_proc_map.get(low, "") if hasattr(self, '_module_proc_map') else ""
        is_module_call = bool(mod_name)

        if is_intr:
            c_name = sym.cpp_name if sym else f"f2c::{low}"
            call_expr = CppFunctionCall(name=c_name, args=arg_exprs, is_intrinsic=True)
            return [CppExprStmt(expr_obj=call_expr)]

        alt_labels = stmt.get("alternate_return_labels", [])
        if alt_labels:
            if low in self._contained_lambda_names:
                alt_call_name = low
            elif is_module_call:
                alt_call_name = f"F2C_ABI_MODULE({mod_name}, {low})"
            else:
                alt_call_name = f"F2C_ABI_PROC({low})"
            alt_call_text = f"_f2c_alt_ret_0 = {alt_call_name}({', '.join(arg_strs)})"
            alt_call_expr = CppRawExpr(text=alt_call_text)
            block_stmts = [CppVarDecl(name="_f2c_alt_ret_0", type=CppFundamentalType("f2c_integer", self.int_width))]
            block_stmts.append(CppExprStmt(expr_obj=alt_call_expr))
            for i, lbl in enumerate(alt_labels):
                if isinstance(lbl, int) and lbl > 0:
                    block_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"if (_f2c_alt_ret_0 == {i + 1}) goto label_{lbl}")))
            return [CppCompound(stmts=block_stmts)]

        if is_external_param:
            void_pname = f"_p_{low}"
            void_arg_strs = []
            for a in args:
                aname = a.get("name", "").lower() if isinstance(a, dict) and a.get("__type__") == "Identifier" else ""
                if aname:
                    void_arg_strs.append(f"(void*)&{aname}")
                else:
                    void_arg_strs.append(f"f2c_arg({self._expr_str(a)})" if self._expr_str(a) else "(void*)0")
            call_text = f"reinterpret_cast<void (*)(void*)>({void_pname})({', '.join(void_arg_strs)})"
            result_stmts = stmts_before + [CppExprStmt(expr_obj=CppRawExpr(text=call_text))]
            return result_stmts
        elif is_module_call:
            callee_name = f"F2C_ABI_MODULE({mod_name}, {low})"
            call_expr = CppFunctionCall(name=callee_name, args=arg_exprs)
        elif low in self._contained_lambda_names:
            # Call to a contained subprogram lambda — use lambda name directly
            callee_name = low
            call_expr = CppFunctionCall(name=low, args=arg_exprs)
        else:
            callee_name = f"F2C_ABI_PROC({low})"
            call_expr = CppF2CAbiCall(name=low, args=arg_exprs)
        call_text = f"{callee_name}({', '.join(arg_strs)})"
        result_stmts = stmts_before + [CppExprStmt(expr_obj=call_expr)]
        return result_stmts

    # ═══════════════════════════════════════════════════════════════
    # Control flow (stubs)
    # ═══════════════════════════════════════════════════════════════

    def _transform_if(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform an IF block."""
        cond_str = self._expr_str(stmt.get("condition"))
        cond_obj = self._transform_expr(stmt.get("condition"))
        if cond_str is None:
            return None

        then_body = self._process_body_with_labels(stmt.get("then_body", []))
        else_body = self._process_body_with_labels(stmt.get("else_body", []))

        # Build a nested else-if chain: for each eif, wrap into a CppIf
        # whose else_body is either the next eif or the original else_body.
        for eif in reversed(stmt.get("else_if_blocks", [])):
            eif_cond_str = self._expr_str(eif.get("condition"))
            if eif_cond_str:
                eif_body = self._process_body_with_labels(eif.get("then_body", []))
                else_body = [CppIf(cond_obj=CppRawExpr(text=eif_cond_str), then_body=eif_body, else_body=else_body)]

        return [CppIf(cond_obj=cond_obj, then_body=then_body, else_body=else_body)]

    def _emit_label_once(self, label_val: int, stmts: list):
        """Emit CppLabel only if not already emitted in this file."""
        if label_val not in self._emitted_labels:
            self._emitted_labels.add(label_val)
            stmts.append(CppLabel(label=label_val))

    def _process_body_with_labels(self, body_list: list, declared: dict = None) -> List[CppStatement]:
        """Process a list of body statements, emitting CppLabel for labeled statements."""
        result = []
        for s in body_list:
            lbl = s.get("label", 0) if isinstance(s, dict) else 0
            if lbl:
                self._emit_label_once(lbl, result)
            r = self._transform_statement(s, declared or {})
            if r:
                result.extend(r if isinstance(r, list) else [r])
        return result

    def _transform_do(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a DO loop (regular or DO WHILE)."""
        is_do_while = stmt.get("is_do_while", False)

        if is_do_while:
            return self._transform_do_while(stmt)

        var = stmt.get("var_name", "").lower()
        start = self._expr_str(stmt.get("start"))
        end = self._expr_str(stmt.get("end"))
        step = self._expr_str(stmt.get("step", None))

        if var is None or var == "" or start is None or end is None:
            return None

        end_expr = self._transform_expr(stmt.get("end"))
        var_ref = CppVariableRef(name=var)
        cond_obj = CppBinaryOp(left=var_ref, op=" <= ", right=end_expr) if end_expr else None

        step_str = step or "1"
        init = f"{var} = {start}"
        cond = f"{var} <= {end}"
        if step_str == "1":
            incr = f"++{var}"
        else:
            incr = f"{var} += {step_str}"

        body_stmts = self._process_body_with_labels(stmt.get("body", []))

        # Named loop: add _break label after body for EXIT, _continue label
        # before end for CYCLE. The EXIT/CYCLE handlers in _transform_statement
        # emit "goto {name}_break" / "goto {name}_continue".
        loop_name = stmt.get("construct_name", "")
        if loop_name:
            body_stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{loop_name}_continue:")))
            return [
                CppFor(init=init, cond_obj=cond_obj, incr=incr, body=body_stmts),
                CppExprStmt(expr_obj=CppRawExpr(text=f"{loop_name}_break:")),
            ]

        do_label = stmt.get("label", 0)
        if do_label:
            self._emit_label_once(do_label, body_stmts)

        return [CppFor(init=init, cond_obj=cond_obj, incr=incr, body=body_stmts)]

    def _transform_do_while(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a DO WHILE loop into a for loop with condition."""
        cond_str = self._expr_str(stmt.get("while_condition"))
        cond_obj = self._transform_expr(stmt.get("while_condition"))
        if cond_str is None:
            return None

        body_stmts = self._process_body_with_labels(stmt.get("body", []))

        return [CppFor(init="", cond_obj=cond_obj, incr="", body=body_stmts)]

    def _transform_goto(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a GOTO statement.
        
        Handles both regular GOTO (unconditional jump to label) and
        assigned/assigned-computed GOTO: GO TO var, (L1, L2, ...)
        which dispatches at runtime based on the value of var.
        """
        is_assigned = stmt.get("is_assigned", False)
        if is_assigned:
            label_var = stmt.get("label_variable", "").lower()
            allowed = stmt.get("allowed_labels", [])
            if label_var and allowed:
                cases = []
                for lbl in allowed:
                    cases.append(f"case {lbl}: goto label_{lbl};")
                switch = f"switch ({label_var}) {{ {' '.join(cases)} }}"
                return [CppExprStmt(expr_obj=CppRawExpr(text=switch))]
            return None
        target = stmt.get("target_label", 0)
        if target:
            return [CppGoto(label=target)]
        return None

    def _transform_return(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a RETURN statement."""
        alt_idx = stmt.get("alternate_index", 0)
        if alt_idx > 0:
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"_f2c_alt_ret = {alt_idx}; return _f2c_alt_ret"))]
        alt_var = stmt.get("alternate_var", "")
        if alt_var:
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"_f2c_alt_ret = {alt_var}; return _f2c_alt_ret"))]
        # In a FUNCTION, return the function-name variable value
        if self._current_func_name:
            return [CppReturn(value=self._current_func_name)]
        return [CppReturn()]

    def _transform_stop(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a STOP statement. Supports stop code and stop string."""
        msg = stmt.get("message", "")
        if msg:
            try:
                val = int(msg)
                return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::stop({val})"))]
            except ValueError:
                return [CppExprStmt(expr_obj=CppRawExpr(text=f'f2c::stop("{msg}")'))]
        else:
            # Bare STOP: no message, just exit
            return [CppExprStmt(expr_obj=CppRawExpr(text="std::exit(0)"))]

    def _transform_nullify(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform NULLIFY(p) → p = nullptr or p.clear()."""
        name = stmt.get("name", "").lower()
        if not name:
            return None
        sym = self.symtab.lookup(name)
        if sym and sym.is_array:
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"{name} = {{}}"))]
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"{name} = nullptr"))]

    def _transform_allocate(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform ALLOCATE(arr(n)) → arr.resize(n)."""
        stat_var = stmt.get("stat_var", "")
        stmts = []
        for alloc in stmt.get("allocations", []):
            var_name = alloc.get("name", "").lower().replace("%", ".")
            shape = alloc.get("shape", [])
            if not shape:
                continue
            size_exprs = [self._expr_str(s) for s in shape]
            if not size_exprs or any(s is None for s in size_exprs):
                continue
            dim_args = ", ".join(size_exprs) if len(size_exprs) > 1 else size_exprs[0]
            if stat_var:
                stmts.append(CppExprStmt(
                    expr=f"{_safe_ident(stat_var)} = {var_name}.resize({dim_args})",
                    expr_obj=CppRawExpr(text=f"{_safe_ident(stat_var)} = {var_name}.resize({dim_args})")))
            else:
                stmts.append(CppExprStmt(
                    expr=f"{var_name}.resize({dim_args})",
                    expr_obj=CppRawExpr(text=f"{var_name}.resize({dim_args})")))
        return stmts if stmts else None

    def _transform_deallocate(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform DEALLOCATE(p) → p.clear()."""
        stmts = []
        for alloc_name in stmt.get("allocations", []):
            aname = alloc_name.lower().replace("%", ".") if isinstance(alloc_name, str) else ""
            if not aname:
                continue
            if "%" in (alloc_name if isinstance(alloc_name, str) else ""):
                stmts.append(CppExprStmt(
                    expr=f"{aname}.deallocate()",
                    expr_obj=CppRawExpr(text=f"{aname}.deallocate()")))
            else:
                stmts.append(CppExprStmt(
                    expr=f"{aname}.clear()",
                    expr_obj=CppRawExpr(text=f"{aname}.clear()")))
                stmts.append(CppExprStmt(
                    expr=f"{aname}.shrink_to_fit()",
                    expr_obj=CppRawExpr(text=f"{aname}.shrink_to_fit()")))
        return stmts if stmts else None

    def _transform_pointer_assignment(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform => pointer assignment: p => target."""
        target = stmt.get("target", {})
        value = stmt.get("value", {})
        tgt_name = target.get("name", "").lower() if isinstance(target, dict) else ""
        if not tgt_name:
            return None
        sym = self.symtab.lookup(tgt_name)
        is_pointer = sym is not None and sym.is_pointer
        if is_pointer:
            if isinstance(value, dict) and value.get("__type__") == "Identifier":
                val_name = value.get("name", "").lower()
                return [CppExprStmt(expr_obj=CppRawExpr(text=f"{tgt_name} = &{val_name}"))]
            else:
                val_str = self._expr_str(value)
                if val_str:
                    return [CppExprStmt(expr_obj=CppRawExpr(text=f"{tgt_name} = &({val_str})"))]
        return None

    def _transform_pointer_stmt(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform Cray POINTER statement: POINTER (ptr, pointee(dims))."""
        stmts = []
        for pair in stmt.get("pairs", []):
            ptr_name = pair.get("pointer", "").lower()
            pointee_name = pair.get("pointee", "").lower()
            dims = pair.get("dims", [])
            ptr_sym = self.symtab.lookup(ptr_name)
            if ptr_sym is None or ptr_sym.cpp_type is None:
                stmts.append(CppVarDecl(
                    name=_safe_ident(ptr_name),
                    type=CppFundamentalType("f2c_ptr_int", 8),
                ))
            pointee_sym = self.symtab.lookup(pointee_name)
            if pointee_sym and pointee_sym.cpp_type:
                if dims:
                    rank = len(dims)
                    arr_type_name = f"f2c::arr<{_cpp_type_name(pointee_sym.cpp_type)}, {rank}>"
                    stmts.append(CppVarDecl(
                        name=_safe_ident(pointee_name),
                        type=CppFundamentalType(arr_type_name, 0),
                    ))
                else:
                    pointee_str = _cpp_type_name(pointee_sym.cpp_type)
                    stmts.append(CppVarDecl(
                        name=_safe_ident(pointee_name),
                        type=CppFundamentalType(f"{pointee_str}*", 0),
                        init="nullptr",
                    ))
        return stmts if stmts else None

    def _transform_arithmetic_if(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform an Arithmetic IF: IF (X) NEG, ZERO, POS."""
        expr = self._expr_str(stmt.get("expression"))
        neg = stmt.get("neg_label", 0)
        zero = stmt.get("zero_label", 0)
        pos = stmt.get("pos_label", 0)
        if expr is None or not (neg or zero or pos):
            return None
        if_text = f"if ({expr} < 0) goto label_{neg}; " \
                  f"else if ({expr} == 0) goto label_{zero}; " \
                  f"else goto label_{pos};"
        return [CppExprStmt(expr_obj=CppRawExpr(text=if_text))]

    def _transform_computed_goto(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a Computed GOTO: GOTO (L1, L2, L3), I."""
        labels = stmt.get("labels", [])
        expr = self._expr_str(stmt.get("expression"))
        if not labels or expr is None:
            return None
        cases = []
        for i, lbl in enumerate(labels):
            cases.append(f"case {i + 1}: goto label_{lbl};")
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"switch ({expr}) {{ {' '.join(cases)} }}"))]

    def _transform_select_case(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a SELECT CASE into a switch statement."""
        expr_str = self._expr_str(stmt.get("select_expr"))
        expr_obj = self._transform_expr(stmt.get("select_expr"))
        if expr_str is None:
            return None
        cases = stmt.get("cases", [])
        cpp_cases = []
        for case in cases:
            case_exprs = case.get("case_value", [])
            body_stmts = []
            for s in case.get("body", []):
                r = self._transform_statement(s, {})
                if r:
                    body_stmts.extend(r if isinstance(r, list) else [r])
            if case_exprs:
                for cv in case_exprs:
                    cpp_cases.append(CppCase(
                        value=self._expr_str(cv) or "?",
                        body=list(body_stmts),
                    ))
            else:
                cpp_cases.append(CppCase(value="", body=body_stmts, is_default=True))
        return [CppSwitch(cases=cpp_cases, expr_obj=expr_obj)]

    def _transform_where(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a WHERE construct."""
        # Simplified: emit a for loop with the mask
        return None  # Not yet implemented

    def _transform_forall(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a FORALL construct."""
        return None  # Not yet implemented

    # ═══════════════════════════════════════════════════════════════
    # I/O
    # ═══════════════════════════════════════════════════════════════

    def _transform_io(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform an I/O statement (WRITE/READ/PRINT/OPEN/CLOSE)."""
        io_type = stmt.get("io_type", "WRITE").lower()
        unit = stmt.get("unit", 6)
        fmt = stmt.get("fmt", "*")
        io_list = stmt.get("io_list", [])

        if io_type in ("write", "print"):
            internal_file = stmt.get("internal_file", None)
            if internal_file:
                # Disambiguate internal vs file write: if the internal_file
                # target is not a CHARACTER variable, it's a file unit number.
                _is_char_unit = False
                if isinstance(internal_file, dict):
                    _iname = internal_file.get("name", "").lower()
                    _isym = self.symtab.lookup(_iname)
                    if _isym and isinstance(_isym.cpp_type, CppStringType):
                        _is_char_unit = True
                elif isinstance(internal_file, str):
                    _iname = internal_file.lower()
                    _isym = self.symtab.lookup(_iname)
                    if _isym and isinstance(_isym.cpp_type, CppStringType):
                        _is_char_unit = True
                if not _is_char_unit:
                    internal_file = None  # INTEGER variable → fall through to file write

            if internal_file:
                # Internal file WRITE: write(char_var, fmt) items
                tgt_str = self._expr_str(internal_file)
                if not tgt_str:
                    return []  # can't handle — skip
                if io_type == "print":
                    return []  # internal PRINT not supported
                fmt_str = self._format_to_str(stmt)

                # Handle substring target (e.g. buf(2:4)) via sprintf_sub
                if isinstance(internal_file, dict) and internal_file.get("__type__") in ("ArrayRef", "SubstringRef"):
                    name = internal_file.get("name", "").lower()
                    indices = internal_file.get("indices", [])
                    sub = indices[0] if indices else [1, 1]
                    start_e = self._expr_str(sub[0] if isinstance(sub, list) else sub)
                    end_e = self._expr_str(sub[1] if isinstance(sub, list) else sub)
                    if name and start_e and end_e:
                        item_strs = []
                        for item in io_list:
                            s = self._transform_io_item(item)
                            if s:
                                item_strs.append(s)
                        if item_strs:
                            expr = f"f2c::sprintf_sub({name}, {start_e}, {end_e}, {fmt_str}, {', '.join(item_strs)})"
                        else:
                            expr = f"f2c::sprintf_sub({name}, {start_e}, {end_e}, {fmt_str})"
                        return [CppExprStmt(expr_obj=CppRawExpr(text=expr))]
                    return []

                # Non-substring internal WRITE: use f2c::sprintf builder
                if fmt_str:
                    write_base = f"f2c::sprintf({tgt_str}, {fmt_str})"
                else:
                    write_base = f"f2c::sprintf({tgt_str})"
                item_strs = []
                for item in io_list:
                    # For single-char CHARACTER literals, emit as C++ char 'X'
                    # (not C++ string "X"), so sprintf_builder operator, uses
                    # the char overload (handles %c vs %s correctly).
                    if isinstance(item, dict) and item.get("__type__") == "Literal" and item.get("lit_type") == "CHARACTER":
                        raw = str(item.get("value", ""))
                        raw_inner = raw.strip("'") if raw.startswith("'") else raw.strip('"')
                        if len(raw_inner) == 1:
                            c = raw_inner
                            if c == "'": c = "\\'"
                            elif c == "\\": c = "\\\\"
                            item_strs.append(f"'{c}'")
                            continue
                    s = self._transform_io_item(item)
                    if s:
                        item_strs.append(s)
                if item_strs:
                    write_expr = ", ".join([write_base] + item_strs)
                else:
                    write_expr = write_base
                return [CppExprStmt(expr_obj=CppRawExpr(text=write_expr))]
            actual_unit = self._resolve_unit(unit)
            actual_unit = self._resolve_unit(unit)
            fmt_str = self._format_to_str(stmt)
            advance = stmt.get("advance", "")
            if fmt_str:
                if advance and advance.upper() == "NO":
                    parts = [f"f2c::write({actual_unit}, {fmt_str}, advance=false)"]
                else:
                    parts = [f"f2c::write({actual_unit}, {fmt_str})"]
            else:
                parts = [f"f2c::write({actual_unit})"]
            for item in io_list:
                s = self._transform_io_item(item)
                if s:
                    parts.append(s)
            expr = ", ".join(parts)
            return [CppExprStmt(expr_obj=CppRawExpr(text=expr))]

        elif io_type == "read":
            actual_unit = self._resolve_unit(unit)
            fmt_str = self._format_to_str(stmt)
            end_label = stmt.get("end_label", 0)
            err_label = stmt.get("err_label", 0)
            iostat_var = stmt.get("iostat_var", "")
            internal_file = stmt.get("internal_file", None)

            # Determine the base read expression (external file or internal string)
            if internal_file:
                tgt_str = self._expr_str(internal_file)
                if tgt_str:
                    if fmt_str:
                        read_base = f"f2c::read_str({tgt_str}, {fmt_str})"
                    else:
                        read_base = f"f2c::read_str({tgt_str})"
                else:
                    read_base = f"f2c::read({actual_unit})"
            else:
                if fmt_str:
                    read_base = f"f2c::read({actual_unit}, {fmt_str})"
                else:
                    read_base = f"f2c::read({actual_unit})"

            # Build item strings for the io_list
            item_strs = []
            for item in io_list:
                s = self._transform_io_item(item)
                if s:
                    item_strs.append(s)

            # When err/end/iostat is present, need a named variable to check afterward
            if end_label or err_label or iostat_var:
                var_name = f"_f2c_rd_{self._cat_counter}"
                self._cat_counter += 1
                stmts: List[CppStatement] = [
                    CppExprStmt(expr_obj=CppRawExpr(text=f"auto {var_name} = {read_base}")),
                ]
                if iostat_var:
                    stmts.append(CppExprStmt(
                        expr=f"{var_name}.iostat({iostat_var})",
                        expr_obj=CppRawExpr(text=f"{var_name}.iostat({iostat_var})"),
                    ))
                for item_str in item_strs:
                    stmts.append(CppExprStmt(
                        expr=f"{var_name}, {item_str}",
                        expr_obj=CppRawExpr(text=f"{var_name}, {item_str}"),
                    ))
                # _consume_record() is only needed for external file reads
                # (f2c::read on a unit), not for read_str (internal file reads).
                if not internal_file:
                    stmts.append(CppExprStmt(
                        expr=f"{var_name}._consume_record()",
                        expr_obj=CppRawExpr(text=f"{var_name}._consume_record()"),
                    ))
                if err_label:
                    stmts.append(CppExprStmt(
                        expr=f"if (!{var_name}.ok()) goto label_{err_label}",
                        expr_obj=CppRawExpr(text=f"if (!{var_name}.ok()) goto label_{err_label}"),
                    ))
                if end_label:
                    stmts.append(CppExprStmt(
                        expr=f"if ({var_name}.was_eof() || ({var_name}.fp && feof({var_name}.fp))) goto label_{end_label}",
                        expr_obj=CppRawExpr(text=f"if ({var_name}.was_eof() || ({var_name}.fp && feof({var_name}.fp))) goto label_{end_label}"),
                    ))
                return stmts
            else:
                # No labels: single comma-chain expression
                read_parts = [read_base] + item_strs
                read_expr = ", ".join(read_parts)
                return [CppExprStmt(expr_obj=CppRawExpr(text=read_expr))]

        elif io_type == "open":
            chain = [f"f2c::open({actual_unit})"]
            for key in ("file", "status", "access", "form", "recl",
                         "position", "action", "delim", "pad", "blank", "err"):
                val = stmt.get(key)
                if val is not None and val != "":
                    chain.append(f'.{key}("{val}")')
            return [CppExprStmt(expr_obj=CppRawExpr(text="".join(chain)))]

        elif io_type == "close":
            actual_unit = self._resolve_unit(unit)
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::close({actual_unit})"))]

        elif io_type == "rewind":
            actual_unit = self._resolve_unit(unit)
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::rewind({actual_unit})"))]

        elif io_type == "backspace":
            actual_unit = self._resolve_unit(unit)
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::backspace({actual_unit})"))]

        elif io_type == "endfile":
            actual_unit = self._resolve_unit(unit)
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::endfile({actual_unit})"))]

        elif io_type == "inquire":
            actual_unit = self._resolve_unit(unit)
            file_val = stmt.get("file", "")
            if file_val:
                if isinstance(file_val, dict):
                    fname = file_val.get("name", "").lower()
                    chain = f"f2c::inquire_file({fname})"
                else:
                    chain = f'f2c::inquire_file("{file_val}")'
            elif unit is not None:
                actual_unit = self._resolve_unit(unit)
                chain = f"f2c::inquire({actual_unit})"
            else:
                return []
            # Boolean/INTEGER specifiers
            for spec_attr, spec_key in [
                ("exist_var", "exist"), ("opened_var", "opened"),
                ("named_var", "named"), ("number_var", "number"),
                ("recl_var", "recl"), ("nextrec_var", "nextrec"),
            ]:
                vn = stmt.get(spec_attr)
                if vn and isinstance(vn, dict):
                    chain += f'.{spec_key}({vn.get("name", "").lower()})'
            # String/CHARACTER specifiers
            for spec_attr, spec_key in [
                ("name_var", "name"), ("sequential_var", "sequential"),
                ("direct_var", "direct"), ("access_var", "access"),
                ("blank_var", "blank"), ("formatted_var", "formatted"),
                ("form_var", "form"),
            ]:
                vn = stmt.get(spec_attr)
                if vn and isinstance(vn, dict):
                    vn_name = vn.get("name", "").lower()
                    chain += f'.{spec_key}({vn_name}.data(), {vn_name}.capacity())'
            return [CppExprStmt(expr_obj=CppRawExpr(text=chain))]

        # Unknown I/O type — flag as unhandled
        raise ValueError(f"Unhandled I/O type: {io_type}")

    def _collect_format_labels(self, unit: dict) -> Dict[int, str]:
        """Scan body for FORMAT statements and build a label->text map."""
        fmt_map: Dict[int, str] = {}
        for stmt in unit.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Format":
                label = stmt.get("label", 0)
                # format_string is the full FORMAT text
                fmt_str = stmt.get("format_string", "")
                if not fmt_str:
                    # Fallback: check items
                    items = stmt.get("items", [])
                    if items:
                        fmt_str = "(" + ", ".join(str(i) for i in items) + ")"
                if label and fmt_str:
                    fmt_map[label] = str(fmt_str)
        return fmt_map

    def _resolve_unit(self, unit):
        """Resolve the I/O unit number. ``*`` → 6 (stdout).
        
        Returns either an int literal or a C++ expression string.
        """
        if unit is None or unit == "*":
            return 6
        if isinstance(unit, int):
            return unit
        if isinstance(unit, dict):
            lit_val = unit.get("value")
            if lit_val is not None:
                try:
                    return int(lit_val)
                except (ValueError, TypeError):
                    pass
        # String variable name (e.g. 'iunit') — use as-is
        if isinstance(unit, str):
            return unit
        return 6

    @staticmethod
    def _cpp_escape_format(text: str) -> str:
        """Escape a FORMAT string for use as a C++ string literal."""
        # Handle single-quote-within-single-quote: ''' -> '
        # Fortran represents ' as '' within a string, so we need to convert
        result = text.replace("\\", "\\\\").replace('"', '\\"')
        # Convert Fortran '' (escaped quote within string) to C++ '
        result = result.replace("''", "'")
        return result

    @staticmethod
    def _convert_hollerith(fmt: str) -> str:
        """Convert Hollerith format specifiers like (3hABC) to (ABC).
        
        Only converts simple (non-nested) formats. Complex formats with
        commas or nested parentheses are left for the runtime handler.
        """
        import re
        if not re.search(r'\d+[hH]', fmt):
            return fmt
        if ',' in fmt:
            return fmt
        depth = 0
        for ch in fmt:
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            if depth > 1:
                return fmt
        result = fmt
        while True:
            m = re.search(r'(\d+)[hH]', result)
            if not m:
                break
            count = int(m.group(1))
            start = m.start()
            after_h = m.end()
            text_end = min(after_h + count, len(result))
            replacement = result[after_h:text_end]
            result = result[:start] + replacement + result[text_end:]
        return result

    def _fort_type_size(self, fort_type: str) -> int:
        """Return byte size of a Fortran type, respecting -i8/-r8 defaults."""
        t = fort_type.upper()
        if t == "CHARACTER":
            return 1
        if t in ("DOUBLE PRECISION", "DOUBLE"):
            return 8 if self.real_width == 4 else 16
        if t == "COMPLEX":
            rw = self.real_width or 4
            return 2 * (rw if rw in (4, 8) else 4)
        if t == "LOGICAL":
            return self.int_width or 4
        import re
        m = re.match(r'(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)', t)
        if m:
            return int(m.group(2))
        if t == "INTEGER":
            return self.int_width or 4
        if t == "REAL":
            return self.real_width or 4
        return 4

    def _format_to_str(self, stmt: dict) -> Optional[str]:
        """Convert a FORMAT specifier to a C++ string expression."""
        import re
        fmt_label = stmt.get("fmt_label", 0)
        fmt = stmt.get("fmt")

        if fmt_label:
            label_text = self._format_labels.get(fmt_label, "")
            if label_text:
                return f'"{self._cpp_escape_format(label_text)}"'
            return None

        if fmt is None or fmt == "*":
            return None
        if isinstance(fmt, str):
            # fmt is like "'(a, i3)'" — Fortran single-quoted
            inner = fmt.strip("'")
            had_hollerith = bool(re.search(r'\d+[hH]', inner))
            inner = self._convert_hollerith(inner)
            # Pure Hollerith format (e.g. '(1hb)' → '(b)'): the content inside
            # parens has no format descriptors — emit as CHARACTER literal.
            if had_hollerith and re.match(r'\([a-zA-Z \t]+\)$', inner):
                return f"\"'{self._cpp_escape_format(inner[1:-1])}'\""
            return f'"{self._cpp_escape_format(inner)}"'
        if isinstance(fmt, dict):
            ft = fmt.get("__type__", "")
            if ft == "Literal" and fmt.get("lit_type") == "CHARACTER":
                raw = str(fmt.get("value", "")).strip("'")
                had_hollerith = bool(re.search(r'\d+[hH]', raw))
                raw = self._convert_hollerith(raw)
                # Pure Hollerith format — emit as CHARACTER literal
                if had_hollerith and re.match(r'\([a-zA-Z \t]+\)$', raw):
                    return f"\"'{self._cpp_escape_format(raw[1:-1])}'\""
                return f'"{self._cpp_escape_format(raw)}"'
        return None

    def _build_open_args(self, stmt: dict) -> list:
        """Build argument list for f2c::open()."""
        args = [str(stmt.get("unit", 0))]
        for key in ("file", "status", "access", "form", "recl",
                     "position", "action", "delim", "pad", "blank"):
            val = stmt.get(key)
            if val is not None and val != "":
                args.append(f"\"{key}={val}\"")
        return args

    def _transform_io_item(self, item) -> Optional[str]:
        """Transform an I/O list item, handling ImpliedDo specially."""
        if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
            return self._transform_implied_do(item)
        # ArrayRef with range indices in I/O context (e.g. smat(1, 1:36))
        # cannot be emitted as simple comma args — the runtime arr has no
        # overload for expanded range indices. Trigger fallback by raising.
        if isinstance(item, dict) and item.get("__type__") == "ArrayRef":
            for idx in item.get("indices", []):
                if isinstance(idx, list) and len(idx) == 2:
                    # Range index found — raise to trigger fallback
                    raise ValueError("ArrayRef with range indices in I/O: not supported")
        return self._expr_str(item)

    def _transform_array_constructor(self, node: dict) -> Optional[CppExpression]:
        """Transform an array constructor ``(/1, 2, 3/)`` to initializer list ``{1, 2, 3}``."""
        values = node.get("values", [])
        parts = []
        for v in values:
            s = self._expr_str(v)
            if s is not None:
                parts.append(s)
        if not parts:
            return None
        return CppRawExpr(text="{" + ", ".join(parts) + "}")

    def _transform_implied_do(self, node: dict) -> Optional[str]:
        """Transform an Implied DO loop in I/O context."""
        var = node.get("var", "i")
        start = self._expr_str(node.get("start"))
        end = self._expr_str(node.get("end"))
        step = self._expr_str(node.get("step"))
        body = node.get("body", {})

        if start is None or end is None:
            return None

        # Include step if present and not default (1)
        step_part = f", {step}" if step else ""

        # Nested ImpliedDo: capture all by value so outer vars live through
        # recursive for_each flattening. [=] copies everything used from the
        # enclosing scope, including outer lambda parameters.
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            inner = self._transform_implied_do(body)
            if inner:
                return f"f2c::ido({start}, {end}{step_part}, [=](f2c_integer {var}) {{ return {inner}; }})"

        # Multi-body ImpliedDo: (a(i), b(i), i=1,N) → wrap in make_tuple
        # so f2c's visit_implied_value iterates over each member.
        if isinstance(body, list):
            parts = []
            for bi in body:
                if isinstance(bi, dict) and bi.get("__type__") == "ImpliedDo":
                    inner = self._transform_implied_do(bi)
                    if inner:
                        parts.append(inner)
                else:
                    s = self._expr_str(bi)
                    if s:
                        parts.append(s)
            if parts:
                body_expr = f"std::make_tuple({', '.join(parts)})"
                return f"f2c::ido({start}, {end}{step_part}, [=](f2c_integer {var}) {{ return {body_expr}; }})"
            return None

        body_expr = self._expr_str(body)
        if body_expr is None:
            return None

        # If the body just returns the loop variable itself (e.g. (i,i=5,6)),
        # use f2c::ido_ref which modifies the outer variable in place so the
        # post-loop value of i is 7 (Fortran semantics: i ends at last+step).
        if body_expr == var:
            step_val = step or "1"
            return f"f2c::ido_ref({start}, {end}, {step_val}, {var})"

        return f"f2c::ido({start}, {end}{step_part}, [=](f2c_integer {var}) {{ return {body_expr}; }})"

    # ═══════════════════════════════════════════════════════════════
    # DATA (stub)
    # ═══════════════════════════════════════════════════════════════

    def _transform_data(self, stmt: dict) -> Optional[List[CppStatement]]:
        """Transform a DATA statement.

        DATA values are applied to variable declarations during the
        first pass (see ``_collect_data_init``).  This method returns
        None so the DataStmt node is skipped during statement transform.
        """
        return None
