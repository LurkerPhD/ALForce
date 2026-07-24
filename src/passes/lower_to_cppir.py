"""
HIR → CppIR lowering pass.

Takes the parse_result dict (with ctx fully populated by prior passes)
and produces CppTranslationUnit objects ready for the emitter.

Delegates to ``FortranToCppTransformer`` for the actual Fortran→C++
lowering, but passes through the ctx so the transformer consumes
pass-computed data instead of re-deriving it.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.cpp_ir.nodes import CppTranslationUnit


class LowerToCppIRPass(Pass):
    """Lower parse_result → CppIR via transformer delegation.

    Input:  parse_result dict (from prior passes, with ctx populated)
    Output: (parse_result, List[CppTranslationUnit]) — both kept for emitter
    """

    name = "lower-to-cppir"
    description = "Lower Fortran AST to CppIR via transformer"
    input_type = dict
    output_type = dict  # returns {parse_result, cpp_units, shared_headers, errors}

    def __init__(self):
        self._dc = DiagnosticCollector()

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()

        from src.transformer.transformer import FortranToCppTransformer
        from src.cpp_ir.emitter import CppEmitter
        from src.cpp_ir.validation import validate_translation_unit
        from src.semantic.analyzer import SemanticAnalyzer
        import os

        config = {
            "int_width": ctx.int_width,
            "real_width": ctx.real_width,
            "name_suffix": ctx.name_suffix,
            "fortran_compiler": ctx.fortran_compiler,
            "saveall": ctx.fno_automatic,
        }

        # Semantic analysis (still needed for _elemental_funcs, call_graph)
        file_asts = []
        for finfo in input_data.get("files", []):
            if finfo.get("status") != "ok":
                continue
            file_asts.append({
                "file_id": finfo["id"],
                "source_path": finfo.get("source_path", ""),
                "units": finfo.get("units", []),
            })
        analyzer = SemanticAnalyzer()
        analyze_result = analyzer.analyze(file_asts)

        xform_dc = DiagnosticCollector()
        transformer = FortranToCppTransformer(config, diagnostics=xform_dc, ctx=ctx)
        transformer.build_cross_file_map(input_data)

        # Module proc map
        module_proc_map = {}
        for finfo in input_data.get("files", []):
            for unit in finfo.get("units", []):
                if unit.get("__type__") == "Module":
                    mn = unit.get("name", "").lower()
                    for c in unit.get("contains", []):
                        cn = c.get("name", "").lower()
                        if cn:
                            module_proc_map[cn] = mn
        transformer._module_proc_map = module_proc_map

        # Lower each file
        cpp_units: List[CppTranslationUnit] = []
        errors = []
        for finfo in input_data.get("files", []):
            if finfo.get("status") != "ok":
                continue
            sp = finfo.get("source_path", "")
            try:
                tu = transformer.transform_file(finfo, analyze_result)
            except Exception as e:
                errors.append((sp, str(e)))
                continue
            if tu is None:
                errors.append((sp, "transformer returned None"))
                continue
            try:
                validate_translation_unit(tu)
            except Exception as ve:
                self._dc.warning("W020", f"IR validation: {ve}",
                                 SourceLocation(file=sp))
            cpp_units.append(tu)

        if errors:
            for sp, err in errors:
                self._dc.error("E030", f"Lowering failed for {sp}: {err}",
                               SourceLocation(file=sp))

        # Collect shared headers (COMMON blocks)
        all_cbs = []
        for tu in cpp_units:
            all_cbs.extend(tu.common_blocks)
        shared = {}
        if all_cbs:
            emitter = CppEmitter()
            seen = set()
            uq = []
            for cb in all_cbs:
                if cb.cpp_name not in seen:
                    seen.add(cb.cpp_name)
                    uq.append(cb)
            shared["common_blocks.h"] = emitter.emit_common_blocks_header(uq)
            shared["common_blocks.cpp"] = emitter.emit_common_blocks_source(uq)

        # Store result in ctx for emitter
        ctx._cpp_units = cpp_units
        ctx._shared_headers = shared
        ctx._lower_errors = errors

        return PassResult.success(input_data)
