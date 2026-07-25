"""
C++ code emitter — maps CppIR nodes to C++ source text.

Stateless: each ``emit_*`` function creates its own state internally.
No shared mutable state between calls.
"""

from __future__ import annotations
import os
from typing import List, Optional, Set

from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType,
    CppStringType, CppPointerType, CppNamedType,
)
from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock,
    CppFunction, CppParam,
    CppStatement, CppCompound, CppVarDecl, CppExprStmt, CppReturn,
    CppFor, CppIf, CppWhile, CppGoto, CppLabel, CppSwitch, CppCase,
    CppGlobalVar, CppCommonBlock, CppCommonMember,
    CppDataInit, CppLambda, CppStructDef, CppStructMember,
    CppWriteStmt, CppReadStmt,
)
from src.cpp_ir.expressions import CppExpression
from src.abi.mangle import compiler_header_macros
from src.abi.calling import param_void_ptr_name, expand_void_params
from src.abi.types import type_to_string as emit_type


# ── Statement / body emission helpers ───────────────────────────

def _emit_var_decl(stmt: CppVarDecl, lines: List[str], indent: int):
    """Emit a variable declaration.  Uses ``init_expr`` exclusively.

    Legacy ``init`` strings are auto-converted to ``CppLiteral`` by
    ``CppVarDecl.__post_init__`` (architecture audit M-1b).
    """
    prefix = ""
    if stmt.is_constexpr:
        prefix += "constexpr "
    if stmt.is_static:
        prefix += "static "
    if stmt.is_const and not stmt.is_constexpr:
        prefix += "const "
    if stmt.is_extern:
        prefix += "extern "
    cpp_type_str = emit_type(stmt.type)
    cpp_type = stmt.type

    if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
        dim_args = ", ".join(cpp_type.extents)
        if stmt.init_expr is not None:
            init = f" = {stmt.init_expr.render(emit_type)}"
        else:
            init = f"({dim_args})"
    else:
        is_string = "fstring" in cpp_type_str
        if stmt.init_expr is not None:
            init = f" = {stmt.init_expr.render(emit_type)}"
        elif is_string:
            init = " = {}"
        else:
            init = " = {0}"

    comment = f"  // {stmt.comment}" if stmt.comment else ""
    lines.append("    " * indent + f"{prefix}{cpp_type_str} {stmt.name}{init};{comment}")


def _emit_for(stmt: CppFor, lines: List[str], indent: int):
    """Emit a for loop."""
    cond = stmt.cond_obj.render(emit_type) if stmt.cond_obj else ""
    lines.append("    " * indent + f"for ({stmt.init}; {cond}; {stmt.incr})" + " {")
    for s in stmt.body:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")


def _emit_while(stmt: CppWhile, lines: List[str], indent: int):
    """Emit a while loop."""
    cond = stmt.cond_obj.render(emit_type) if stmt.cond_obj else ""
    lines.append("    " * indent + f"while ({cond})" + " {")
    for s in stmt.body:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")


def _emit_if(stmt: CppIf, lines: List[str], indent: int):
    """Emit an if statement."""
    cond = stmt.cond_obj.render(emit_type) if stmt.cond_obj else ""
    lines.append("    " * indent + f"if ({cond})" + " {")
    for s in stmt.then_body:
        _emit_statement(s, lines, indent + 1)
    if stmt.else_body:
        lines.append("    " * indent + "} else {")
        for s in stmt.else_body:
            _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")


def _emit_switch(stmt: CppSwitch, lines: List[str], indent: int):
    """Emit a switch statement."""
    expr = stmt.expr_obj.render(emit_type) if stmt.expr_obj else ""
    lines.append("    " * indent + f"switch ({expr})" + " {")
    for c in stmt.cases:
        if c.is_default:
            lines.append("    " * (indent + 1) + "default:")
        else:
            lines.append("    " * (indent + 1) + f"case {c.value}:")
        for s in c.body:
            _emit_statement(s, lines, indent + 2)
    lines.append("    " * indent + "}")


def _emit_global_var(stmt: CppGlobalVar, lines: List[str], indent: int):
    """Emit a global variable declaration."""
    prefix = ""
    if stmt.is_static:
        prefix = "static "
    elif stmt.is_extern:
        prefix = "extern "
    type_str = emit_type(stmt.type)
    init = f" = {stmt.init}" if stmt.init else ""
    lines.append("    " * indent + f"{prefix}{type_str} {stmt.name}{init};")


def _emit_write(stmt: CppWriteStmt, lines: List[str], indent: int):
    """Emit a WRITE/PRINT I/O statement.

    Emits: f2c::write(unit, fmt), item1, item2, ...;
    With iostat/err: builds a temp variable and chains .iostat() / .ok.
    """
    write_call = f"f2c::write({stmt.unit}"
    if stmt.fmt and stmt.fmt != "*":
        write_call += f", {stmt.fmt}"
    write_call += ")"

    item_renders = [item.render(emit_type) for item in stmt.items if item is not None]
    if stmt.iostat_var or stmt.err_label:
        var = "_f2c_w"
        chain = write_call
        if item_renders:
            chain += ", " + ", ".join(item_renders)
        indent_str = "    " * indent
        lines.append(f"{indent_str}auto {var} = {chain};")
        if stmt.iostat_var:
            lines.append(f"{indent_str}{var}.iostat({stmt.iostat_var});")
        if stmt.err_label:
            lines.append(f"{indent_str}if (!{var}.ok()) goto label_{stmt.err_label};")
    elif item_renders:
        lines.append("    " * indent + f"{write_call}, {', '.join(item_renders)};")
    else:
        lines.append("    " * indent + f"{write_call};")


def _emit_read(stmt: CppReadStmt, lines: List[str], indent: int):
    """Emit a READ I/O statement.

    Emits: f2c::read(unit, fmt), item1, item2, ...;
    """
    read_call = f"f2c::read({stmt.unit}"
    if stmt.fmt and stmt.fmt != "*":
        read_call += f", {stmt.fmt}"
    read_call += ")"

    item_renders = [item.render(emit_type) for item in stmt.items if item is not None]
    var = "_f2c_r"
    indent_str = "    " * indent
    chain = read_call
    if item_renders:
        chain += ", " + ", ".join(item_renders)
    lines.append(f"{indent_str}auto {var} = {chain};")
    if stmt.iostat_var:
        lines.append(f"{indent_str}{var}.iostat({stmt.iostat_var});")
    lines.append(f"{indent_str}{var}._consume_record();")
    if stmt.err_label:
        lines.append(f"{indent_str}if (!{var}.ok()) goto label_{stmt.err_label};")
    if stmt.end_label:
        lines.append(f"{indent_str}if ({var}.end()) goto label_{stmt.end_label};")


def _emit_statement(stmt: CppStatement, lines: List[str], indent: int):
    """Dispatch to the right emitter based on type."""
    if isinstance(stmt, CppCompound):
        lines.append("    " * indent + "{")
        for s in stmt.stmts:
            _emit_statement(s, lines, indent + 1)
        lines.append("    " * indent + "}")
    elif isinstance(stmt, CppVarDecl):
        _emit_var_decl(stmt, lines, indent)
    elif isinstance(stmt, CppExprStmt):
        lines.append("    " * indent + f"{stmt.expr_obj.render(emit_type)};")
    elif isinstance(stmt, CppReturn):
        if stmt.value_expr is not None:
            lines.append("    " * indent + f"return {stmt.value_expr.render(emit_type)};")
        else:
            lines.append("    " * indent + "return;")
    elif isinstance(stmt, CppFor):
        _emit_for(stmt, lines, indent)
    elif isinstance(stmt, CppWhile):
        _emit_while(stmt, lines, indent)
    elif isinstance(stmt, CppIf):
        _emit_if(stmt, lines, indent)
    elif isinstance(stmt, CppGoto):
        lines.append("    " * indent + f"goto label_{stmt.label};")
    elif isinstance(stmt, CppLabel):
        lines.append("    " * (indent - 1) + f"label_{stmt.label}:;")
    elif isinstance(stmt, CppSwitch):
        _emit_switch(stmt, lines, indent)
    elif isinstance(stmt, CppGlobalVar):
        _emit_global_var(stmt, lines, indent)
    elif isinstance(stmt, CppLambda):
        ret = ""
        if stmt.return_type:
            ret = f" -> {emit_type(stmt.return_type)}"
        params = ", ".join(
            f"void* {param_void_ptr_name(p)}" if p.is_void_ptr
            else f"{emit_type(p.type)} {p.name}"
            for p in stmt.params)
        lines.append("    " * indent + f"auto {stmt.name} = [&]({params}){ret}" + " {")
        for s in stmt.body:
            _emit_statement(s, lines, indent + 1)
        lines.append("    " * indent + "};")
    elif isinstance(stmt, CppDataInit):
        lines.append("    " * indent + f"// DATA: {stmt.target} = {stmt.value}")
    elif isinstance(stmt, CppWriteStmt):
        _emit_write(stmt, lines, indent)
    elif isinstance(stmt, CppReadStmt):
        _emit_read(stmt, lines, indent)


# ── Function emission ───────────────────────────────────────────

def _emit_function(func: CppFunction, lines: List[str], indent: int):
    """Emit a function definition."""
    if func.comment:
        lines.append("    " * indent + f"// {func.comment}")
    if func.is_constructor:
        lines.append("    " * indent + "__attribute__((constructor)) void _f2c_blockdata_init() {")
        for s in func.body:
            _emit_statement(s, lines, indent + 1)
        lines.append("    " * indent + "}")
        return

    ret = emit_type(func.return_type)
    if func.is_program and len(func.params) >= 2:
        params_str = "int argc, char** argv"
    else:
        def _param_str(p, used):
            if p.is_void_ptr:
                pname = param_void_ptr_name(p, used)
                used.add(pname)
                return f"void* {pname}"
            else:
                base = f"{emit_type(p.type)} {p.name}"
                if p.default_value is not None:
                    base += f" = {p.default_value}"
                return base
        used_names = set()
        params_str = ", ".join(_param_str(p, used_names) for p in func.params)
    lines.append("    " * indent + f"{ret} {func.name}({params_str})" + " {")
    i = indent + 1

    # Early decls (PARAMETER constants) before void* deref
    if func.early_decls:
        for s in func.early_decls:
            _emit_statement(s, lines, i)
        lines.append("")

    # Void* dereference block
    deref_lines, _ = expand_void_params(func.params)
    if deref_lines:
        for dl in deref_lines:
            lines.append("    " * i + dl)
        lines.append("")

    # Body
    for s in func.body:
        _emit_statement(s, lines, i)

    # Ensure trailing return
    has_return = any(isinstance(s, CppReturn) for s in func.body)
    is_void = isinstance(func.return_type, CppFundamentalType) and func.return_type.name == "void"
    if is_void and not has_return:
        lines.append("    " * i + "return;")
    elif not is_void and not has_return:
        if func.is_program:
            lines.append("    " * i + "return 0;")
        else:
            # Function with non-void return: return the function variable
            # (Fortran ABI: function name IS the return variable name)
            lines.append("    " * i + f"return {func.name};")

    lines.append("    " * indent + "}")


# ── Header emission ─────────────────────────────────────────────

def emit_header(tu: CppTranslationUnit) -> str:
    """Emit the ``.h`` file."""
    lines: List[str] = []
    guard = tu.header_name.upper().replace(".", "_") if tu.header_name else "HEADER_H"
    if guard and guard[0].isdigit():
        guard = "F2C_" + guard
    lines.append(f"// Header for: {tu.source_path}")
    lines.append(f"#ifndef {guard}")
    lines.append(f"#define {guard}")
    lines.append("")
    lines.append('#include "runtime/common.h"')
    for inc in sorted(tu.includes):
        if inc.startswith('"') or inc.startswith("<"):
            lines.append(f"#include {inc}")
        else:
            lines.append(f'#include "{inc}"')
    lines.append("")
    if tu.struct_defs:
        for sd in tu.struct_defs:
            lines.append(f"struct {sd.name}" + " {")
            for m in sd.members:
                mtype = emit_type(m.type)
                if m.array_extents:
                    lines.append(f"    {mtype} {m.name}[{']['.join(m.array_extents)}];")
                else:
                    init = f" = {m.init}" if m.init else ""
                    lines.append(f"    {mtype} {m.name}{init};")
            lines.append("};")
            lines.append("")
    # Forward declarations (wrapped in extern "C" for ABI linkage)
    if tu.forward_decls:
        lines.append('extern "C" {')
        for fd in tu.forward_decls:
            fds = fd if fd.endswith(';') else fd + ';'
            lines.append(f"    {fds}")
        lines.append("} // extern \"C\"")
        lines.append("")
    # Global vars (in header, as extern)
    for gv in tu.global_vars:
        if gv.is_static:
            continue
        ext = "extern " if gv.is_extern else ""
        init = f" = {gv.init}" if gv.init else ""
        lines.append(f"{ext}{emit_type(gv.type)} {gv.name}{init};")
    lines.append(f"#endif // {guard}")
    return "\n".join(lines)


def emit_common_blocks_header(common_blocks: list) -> str:
    """Emit common_blocks.h."""
    lines = ["// Generated by deepf2c -- COMMON block extern declarations",
             "#pragma once",
             '#include <cstdint>',
             "",
             'extern "C" {']
    for cb in common_blocks:
        sym = cb.cpp_name
        sz = cb.size or 8
        lines.append(f"    extern char {sym}[{sz}];")
    lines.append("} // extern \"C\"")
    return "\n".join(lines)


def emit_common_blocks_source(common_blocks: list) -> str:
    """Emit common_blocks.cpp."""
    lines = ['// Generated by deepf2c -- COMMON block definitions',
             '#include "common_blocks.h"',
             "",
             'extern "C" {']
    for cb in common_blocks:
        sym = cb.cpp_name
        sz = cb.size or 8
        lines.append(f"    // COMMON /{cb.name}/ ({sz} bytes)")
        lines.append(f"    char {sym}[{sz}];")
    lines.append("} // extern \"C\"")
    return "\n".join(lines)


# ── Translation unit emission ───────────────────────────────────

def emit_translation_unit(tu: CppTranslationUnit) -> str:
    """Emit the full ``.cpp`` file."""
    lines: List[str] = []
    lines.append(f"// Generated by deepf2c from: {tu.source_path}")
    lines.append(f"// Platform: linux, Compiler: {tu.compiler}")
    lines.append("")
    for macro in compiler_header_macros(tu.compiler):
        lines.append(macro)
    lines.append('#include "runtime/common.h"')
    lines.append('#include "runtime/abi_mangle.h"')
    inc_name = tu.header_name or os.path.splitext(os.path.basename(tu.source_path))[0] + ".h"
    lines.append(f'#include "{inc_name}"')
    lines.append("")
    # Forward declarations with semicolons
    if tu.forward_decls:
        for fd in tu.forward_decls:
            fds = fd if fd.endswith(';') else fd + ';'
            lines.append(fds)
        lines.append("")

    # Global vars
    for gv in tu.global_vars:
        if not gv.is_static:
            continue
        ext = ""
        if gv.is_extern:
            ext = "extern "
        init_str = f" = {gv.init}" if gv.init else " = {0}"
        lines.append(f"{ext}{emit_type(gv.type)} {gv.name}{init_str};")
    if any(gv.is_static for gv in tu.global_vars):
        lines.append("")

    # Split: main() goes outside extern "C", everything else inside
    main_funcs = []
    cblock_funcs = []
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.is_program:
                main_funcs.append(func)
            else:
                cblock_funcs.append(func)

    # Forward declarations for non-main functions (so main() can see them
    # when it's outside extern "C").
    from src.abi.calling import param_void_ptr_name as _pvn
    fwd_seen = set()
    for func in cblock_funcs:
        params = []
        used = set()
        for p in func.params:
            pname = _pvn(p, used)
            used.add(pname)
            params.append(f"void* {pname}")
        fwd_text = f"{emit_type(func.return_type)} {func.name}({', '.join(params)});"
        if fwd_text not in fwd_seen:
            lines.append(fwd_text)
            fwd_seen.add(fwd_text)
    if cblock_funcs:
        lines.append("")

    if cblock_funcs or tu.forward_decls:
        lines.append('extern "C" {')
        for func in cblock_funcs:
            _emit_function(func, lines, 0)
        for fd in tu.forward_decls:
            fds = fd if fd.endswith(';') else fd + ';'
            lines.append(fds)
        lines.append("} // extern \"C\"")

    for func in main_funcs:
        lines.append("")
        _emit_function(func, lines, 0)

    if tu.constructor_functions:
        lines.append('extern "C" {')
        for cf in tu.constructor_functions:
            _emit_function(cf, lines, 0)
        lines.append("} // extern \"C\"")

    return "\n".join(lines)


# ── Backward-compatible class wrapper ───────────────────────────

def emit_abi_func_name(name: str) -> str:
    """Return the ABI-mangled C function name for a Fortran subroutine.

    Delegates to ``AbiTarget.mangle()`` (architecture audit M-5).
    """
    from src.abi.target import DEFAULT_TARGET
    return DEFAULT_TARGET.mangle(name)


def emit_abi_fwd_decl(ret: str, name: str, n_args: int) -> str:
    """Emit an ABI forward declaration string.

    Produces: ``ret F2C_ABI_PROC(name)(void*, void*, ...);``
    """
    args = ", ".join(["void*"] * n_args)
    return f"{ret} F2C_ABI_PROC({name})({args});"


def emit_fwd_decl(func, param_void_ptr_name) -> str:
    """Build a C++ forward declaration string from a CppFunction.

    Generates a properly-typed declaration like::

        void sub_(void* a, f2c_integer b);

    Pure function — no shared mutable state.
    """
    ret = "void"
    if not (isinstance(func.return_type, CppFundamentalType) and func.return_type.name == "void"):
        ret = emit_type(func.return_type)
    used_names = set()
    params = []
    for p in func.params:
        if p.is_void_ptr:
            pname = param_void_ptr_name(p, used_names)
            used_names.add(pname)
            params.append(f"void* {pname}")
        else:
            pname = p.name
            if pname in used_names:
                i = 1
                while f"{pname}_{i}" in used_names:
                    i += 1
                pname = f"{pname}_{i}"
            used_names.add(pname)
            params.append(f"{emit_type(p.type)} {pname}")
    return f"{ret} {func.name}({', '.join(params)});"


class CppEmitter:
    """Stateless emitter — each method is a pure function.

    Kept as a class for backward compatibility.  New code should
    call the module-level functions directly.
    """

    def emit_translation_unit(self, tu):
        return emit_translation_unit(tu)

    def emit_header(self, tu):
        return emit_header(tu)

    def emit_common_blocks_header(self, common_blocks):
        return emit_common_blocks_header(common_blocks)

    def emit_common_blocks_source(self, common_blocks):
        return emit_common_blocks_source(common_blocks)

    def emit_type(self, t: CppType) -> str:
        return emit_type(t)

    def emit_param(self, p: CppParam) -> str:
        if p.is_void_ptr:
            return "void* " + param_void_ptr_name(p)
        return f"{emit_type(p.type)} {p.name}"
