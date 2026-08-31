"""
Step 6: TRANSPILE — Run the full 40-pass pipeline: parse.json → HIR → CppIR → .cpp/.h.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
import sys, os, json, shutil, subprocess

import argparse
from typing import List, Dict
from src.pipeline_utils import read_json, write_json, setup_logging, StepError


def _bundle_runtime(output_dir: str) -> None:
    """Make the generated output self-contained w.r.t. the runtime headers.

    Generated code starts with ``#include "runtime/common.h"`` and relies on
    the compiler seeing a ``runtime/`` directory on its include path.  The
    output directory is always on that path, so exposing ``src/runtime``
    under ``<output_dir>/runtime`` lets the generated ``.cpp``/``.h`` compile
    regardless of any other ``-I`` flags the consumer supplies.  A symlink
    keeps the bundle in sync with ``src/runtime``; on filesystems without
    symlink support the runtime tree is copied instead (build artifacts such
    as precompiled headers, depfiles and object files are omitted).
    """
    runtime_src = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime")
    runtime_dst = os.path.join(output_dir, "runtime")
    if not os.path.isdir(runtime_src):
        return
    if os.path.islink(runtime_dst) or os.path.isdir(runtime_dst):
        return
    os.makedirs(output_dir, exist_ok=True)
    try:
        os.symlink(runtime_src, runtime_dst)
    except OSError:
        import shutil

        def _ignore_build_artifacts(_d, names) -> List[str]:
            return [n for n in names
                    if n.endswith((".gch", ".d", ".o", ".a"))
                    or n == "__pycache__"]

        shutil.copytree(runtime_src, runtime_dst,
                        ignore=_ignore_build_artifacts, symlinks=True)


def _expr_to_fortran(expr) -> str:
    """Serialize a parsed AST expression node back to Fortran source text.

    The stub mirrors the module's Fortran declaration to Fortran consumers,
    so type/length/dimension specifiers that are stored as expression trees
    (``CHARACTER(1*BYTE)``, ``REAL(KIND)``, array bounds) must be rendered
    back to source.  Plain scalars (ints, symbolic names, ``*``) pass
    through verbatim.  Unknown node types render empty — the caller then
    omits the initializer rather than emit a broken declaration.
    """
    if not isinstance(expr, dict):
        return str(expr)
    t = expr.get("__type__")
    if t == "Literal":
        if expr.get("lit_type") == "LOGICAL":
            # The parser stores LOGICAL literals as Python bools; str(False)
            # yields "False", which is not a Fortran literal.  The stub .mod
            # must carry the Fortran logical literal (.false./.true.) so the
            # compiled declaration matches the module's own .cpp
            # (gap_module_var_param_shadow: ``initialized = False`` failed to
            # compile the stub).
            return ".true." if expr.get("value") else ".false."
        return str(expr.get("value", ""))
    if t == "Identifier":
        return str(expr.get("name", ""))
    if t == "FunctionCall":
        # A PARAMETER initializer may be an intrinsic-folding call
        # (``dp = SELECTED_REAL_KIND(12,60)``).  Without a render the
        # initializer is dropped and the stub declares a PARAMETER with no
        # value — gfortran rejects it ("PARAMETER ... missing an
        # initializer"), so the .mod is never emitted and every Fortran
        # consumer of the converted module fails to build
        # (gap_module_var_param_shadow).  Render the call verbatim: the stub
        # compiler evaluates the intrinsic, keeping the declaration faithful
        # to the source.
        args = [a for a in (_expr_to_fortran(x) for x in expr.get("args", []))
                if a]
        if not args:
            return ""
        return f"{expr.get('name')}({', '.join(args)})"
    if t == "BinaryOp":
        return f"({_expr_to_fortran(expr.get('left'))} {expr.get('op')} {_expr_to_fortran(expr.get('right'))})"
    if t == "UnaryOp":
        return f"({expr.get('op')}{_expr_to_fortran(expr.get('operand'))})"
    if t == "ArrayConstructor":
        vals = [v for v in (_expr_to_fortran(x) for x in expr.get("values", []))
                if v]
        if not vals:
            return ""
        return "(/" + ", ".join(vals) + "/)"
    if t == "ImpliedDo":
        # ac-implied-do (F2018 7.8): (ac-value-list, do-var=start, end[, step]).
        # The stub mirrors the module's declaration, so an implied-DO array
        # constructor must render back to source instead of collapsing to an
        # empty "(//)" (which gfortran rejects).
        body = expr.get("body")
        if isinstance(body, list):
            body_text = ", ".join(
                b for b in (_expr_to_fortran(x) for x in body) if b)
        else:
            body_text = _expr_to_fortran(body)
        ctrl = f"{expr.get('var')}={_expr_to_fortran(expr.get('start'))}, " \
               f"{_expr_to_fortran(expr.get('end'))}"
        if expr.get("step") is not None:
            ctrl += f", {_expr_to_fortran(expr.get('step'))}"
        return f"({body_text}, {ctrl})"
    return ""


def _dims_to_fortran(dims) -> str:
    """Serialize a variable's dimension list back to Fortran ``(lo:hi, ...)``."""
    parts = []
    for d in dims or []:
        if not isinstance(d, list) or not d:
            continue
        if d[0] == ":":
            parts.append(":")
        elif len(d) == 1:
            parts.append(_expr_to_fortran(d[0]))
        else:
            parts.append(f"{_expr_to_fortran(d[0])}:{_expr_to_fortran(d[1])}")
    return ", ".join(parts)


def _use_stmt_to_fortran(stmt: dict) -> str:
    """Serialize a USE statement back to Fortran source text."""
    mod = stmt.get("module_name", "")
    if not mod:
        return ""
    if not stmt.get("only_flag"):
        return f"use {mod}"
    parts = []
    for p in stmt.get("rename_pairs", []) or []:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            local, orig = p[0], p[1]
            parts.append(f"{local} => {orig}" if str(local).lower() != str(orig).lower()
                         else str(local))
        elif p:
            parts.append(str(p))
    if not parts:
        return f"use {mod}, only:"
    return f"use {mod}, only: {', '.join(parts)}"


def _module_decl_to_fortran(decl: dict) -> str:
    """Serialize a module-level declaration back to Fortran source text.

    Emits the type specifier (with KIND/CHARACTER length), the captured
    attributes, and each variable with its dimension and initializer.  This
    is the module's Fortran declaration view: the compiled stub .mod must
    name the same variables with the same types the generated C++ defines,
    or a still-Fortran ``USE mod, ONLY: var`` consumer cannot resolve them.
    """
    vtype = str(decl.get("var_type", "")).upper()
    if vtype in ("IMPLICIT", "SAVE"):
        return ""
    tspec = vtype
    if vtype == "CHARACTER":
        cspec = ""
        if decl.get("length_deferred"):
            cspec = "len=:"
        elif decl.get("length_expr") is not None:
            cspec = _expr_to_fortran(decl.get("length_expr"))
        elif decl.get("length_name"):
            ln = decl.get("length_name")
            # ``length_inquiry`` (parser: the length is ``LEN(<ln>)`` — the
            # CHARACTER length of *ln*, not an integer named constant) must
            # survive the round-trip: emitting ``len=<ln>`` for a CHARACTER
            # entity makes gfortran reject the stub ("must be of INTEGER
            # type, found CHARACTER").  Mirrors the C++-side length authority
            # in ``lowering.stmt_hir._auto_len_expr``.
            cspec = f"len=LEN({ln})" if decl.get("length_inquiry") else f"len={ln}"
        elif decl.get("length"):
            cspec = str(decl.get("length"))
        if cspec:
            tspec = f"CHARACTER({cspec})"
    elif decl.get("kind_name"):
        tspec = f"{vtype}({decl.get('kind_name')})"
    elif decl.get("kind"):
        tspec = f"{vtype}({decl.get('kind')})"

    var_parts = []
    for v in decl.get("variables", []):
        if not isinstance(v, dict):
            continue
        name = v.get("name", "")
        if not name:
            continue
        dims = _dims_to_fortran(v.get("dimension", []))
        decl_text = f"{name}({dims})" if dims else name
        iv = v.get("initial_value")
        iv_text = _expr_to_fortran(iv) if iv is not None else ""
        if iv_text:
            decl_text += f" = {iv_text}"
        var_parts.append(decl_text)
    if not var_parts:
        return ""

    # DIMENSION is expressed on the variables (the parser propagates a
    # declaration-level DIMENSION onto each variable), never as a separate
    # attribute keyword here.
    attrs = [a for a in (decl.get("attributes", []) or [])
             if str(a).upper() != "DIMENSION"]
    head = tspec if not attrs else f"{tspec}, {', '.join(attrs)}"
    return f"    {head} :: {', '.join(var_parts)}"


def _type_member_to_fortran(mem: dict) -> str:
    """Serialize one derived-type member back to Fortran source text.

    A member carries the same specifier shape as a module variable
    declaration (type with KIND/CHARACTER length, POINTER/ALLOCATABLE
    attributes, dimensions), so it is rendered with the same rules as
    ``_module_decl_to_fortran``.
    """
    vtype = str(mem.get("var_type", "")).upper()
    if not vtype:
        return ""
    tspec = vtype
    if vtype == "CHARACTER":
        cspec = ""
        if mem.get("length_expr") is not None:
            cspec = _expr_to_fortran(mem.get("length_expr"))
        elif mem.get("length_name"):
            ln = mem.get("length_name")
            # Same ``length_inquiry`` round-trip as module declarations
            # (see ``_module_decl_to_fortran``): a ``LEN(<ln>)`` inquiry is
            # the CHARACTER length of *ln* and must keep its wrapper.
            cspec = f"len=LEN({ln})" if mem.get("length_inquiry") else f"len={ln}"
        elif mem.get("char_len"):
            cspec = str(mem.get("char_len"))
        if cspec:
            tspec = f"CHARACTER({cspec})"
    elif mem.get("kind_name"):
        tspec = f"{vtype}({mem.get('kind_name')})"
    elif mem.get("kind"):
        tspec = f"{vtype}({mem.get('kind')})"

    attrs = []
    if mem.get("is_pointer"):
        attrs.append("POINTER")
    if mem.get("is_allocatable"):
        attrs.append("ALLOCATABLE")
    name = mem.get("name", "")
    if not name:
        return ""
    dims = _dims_to_fortran(mem.get("dimension", []))
    decl_text = f"{name}({dims})" if dims else name
    head = tspec if not attrs else f"{tspec}, {', '.join(attrs)}"
    return f"    {head} :: {decl_text}"


def _type_decl_to_fortran(tdecl: dict) -> str:
    """Serialize a derived type definition (TYPE :: name ... END TYPE) back
    to Fortran source text.

    The stub .mod is the module's Fortran declaration view, so a derived
    type the module defines must be carried into it — otherwise a
    still-Fortran consumer of a ``USE``-associated variable of that type
    cannot resolve the bare type name against the stub .mod
    (gap_module_use_derived_type_transitive: ``USE types_mod, ONLY:
    output_targets`` with types_mod converted and its stub .mod lacking the
    TYPE definition fails with "Symbol 'output_targets' referenced at (1)
    not found in module 'types_mod'").
    """
    name = tdecl.get("name", "")
    if not name:
        return ""
    lines = [f"  type :: {name}"]
    if tdecl.get("is_sequence"):
        lines.append("    sequence")
    for mem in tdecl.get("members", []):
        if not isinstance(mem, dict):
            continue
        m = _type_member_to_fortran(mem)
        if m:
            lines.append(m)
    lines.append(f"  end type {name}")
    return "\n".join(lines)


# Free-form default maximum line length (F2018 6.3.3).  gfortran and ifort
# truncate free-form source past column 132 and treat the truncation as an
# error, so the stub — a text file the transpiler generates itself — must
# never carry an over-long line: the transpiler's output must be compilable
# by a stock toolchain, not depend on the consumer's line-length flags.
# (Different compilers default differently: flang errors past 1000 columns,
# IBM has no default; only "never exceed 132" is portable.)
_FREE_FORM_LINE_LIMIT = 132


def _fortran_comma_splits(line: str):
    """Return positions *after* commas that are safe free-form break points.

    A continuation line may start at any token boundary, but a comma is the
    separator a reader expects a break at (array-constructor elements,
    declaration lists).  Commas inside character literals are content, not
    separators, so they are not break points; ``!`` starts a comment, so
    nothing after it may be split.  Doubled quotes (``''``, ``""``) are
    escaped quotes inside a literal.
    """
    splits = []
    quote = None
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote is not None:
            if ch == quote:
                if i + 1 < n and line[i + 1] == quote:
                    i += 2  # escaped quote inside the literal
                    continue
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "!":
            break
        elif ch == ",":
            splits.append(i + 1)
        i += 1
    return splits


def _find_char_literal(text: str):
    """Return ``(open_idx, close_idx_after_quote)`` of the first character
    literal in *text*, or None.  ``open_idx`` points at the opening quote,
    ``close_idx`` just past the closing quote."""
    quote = None
    start = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    i += 2  # escaped quote inside the literal
                    continue
                return (start, i + 1)
        else:
            if ch in ("'", '"'):
                quote = ch
                start = i
            elif ch == "!":
                return None
        i += 1
    return None


def _split_long_literal(indent: str, text: str, max_col: int):
    """Split a single over-long character literal inside *text*.

    Returns ``(lines, rest)``: *lines* are complete physical lines covering
    the text up to and including the literal's closing quote; *rest* is the
    unconsumed text after the quote (rewrapped by the caller's main loop —
    e.g. further array elements).  Returns None when the text holds no
    literal worth splitting.

    A literal is the one token that cannot be broken at a comma, so the
    split happens inside it: the trailing ``&`` is glued to the content and
    each continuation line starts with ``&`` glued to the content, so the
    reassembled literal contains no inserted blanks (a blank before the
    trailing ``&`` would become part of the literal).  A literal spanning
    several continuations therefore uses line-start ``&`` AND line-end ``&``.
    """
    loc = _find_char_literal(text)
    if loc is None:
        return None
    o, c = loc
    content = text[o + 1 : c - 1]
    prefix = text[: o + 1]
    rest_text = text[c:]
    suf = "&" if rest_text else ""  # statement continues past the literal
    seg1 = max_col - len(indent) - len(prefix) - 1 - len(suf)
    segk = max_col - len(indent) - 2
    seg_last = max_col - len(indent) - 2 - len(suf)
    if seg1 < 8 or segk < 8 or seg_last < 8:
        return None
    lines = []
    if len(content) <= seg1:
        lines.append(indent + prefix + content + suf)
        return lines, rest_text
    lines.append(indent + prefix + content[:seg1] + "&")
    content = content[seg1:]
    while len(content) > segk:
        lines.append(indent + "&" + content[:segk] + "&")
        content = content[segk:]
    if len(content) > seg_last:
        lines.append(indent + "&" + content[:seg_last] + "&")
        content = content[seg_last:]
    lines.append(indent + "&" + content + "'" + suf)
    return lines, rest_text


def _wrap_fortran_line(content: str, max_col: int, indent: str):
    """Wrap *content* (no leading indent) into physical lines ≤ *max_col*.

    Every returned physical line carries *indent*.  Splits happen after
    commas outside character literals; a single over-long character literal
    is split inside itself.  Returns None when no safe split exists — the
    caller keeps the original over-long line instead of emitting broken
    Fortran (a pathological line of nothing but one over-long identifier).
    """
    if len(indent) + len(content) <= max_col:
        return [indent + content]
    budget = max_col - len(indent) - 1  # room for the trailing '&'
    out = []
    while len(indent) + len(content) > max_col:
        pos = None
        for p in _fortran_comma_splits(content):
            if p <= budget:
                pos = p
            else:
                break
        if pos is not None:
            out.append(indent + content[:pos].rstrip() + "&")
            content = content[pos:].lstrip()
            continue
        sub = _split_long_literal(indent, content, max_col)
        if sub is None:
            return None
        lines, content = sub
        out.extend(lines)
    out.append(indent + content)
    return out


def _wrap_fortran_lines(text: str, max_col: int = _FREE_FORM_LINE_LIMIT) -> str:
    """Wrap every logical line of *text* within the free-form line limit.

    The module stub is the module's Fortran declaration view and may carry
    declarations that are legal in the source only under a relaxed
    line-length flag (e.g. a long CHARACTER PARAMETER array constructor).
    ``_compile_module_stubs`` compiles the stub without that flag, so a
    stub rendered as one over-long line fails with "Line truncated" and the
    ``.mod`` is never emitted — breaking every still-Fortran ``USE``
    consumer.  The fix belongs to the stub generator (the authority that
    defines the stub text): it must emit portable Fortran, not depend on
    the consumer's compiler flags.
    """
    out = []
    for line in text.split("\n"):
        stripped = line.lstrip(" \t")
        indent = line[: len(line) - len(stripped)]
        wrapped = _wrap_fortran_line(stripped, max_col, indent)
        if wrapped is None:
            out.append(line)
        else:
            out.extend(wrapped)
    return "\n".join(out)


def _generate_module_stub(unit: dict) -> str:
    mod_name = unit.get("name", "")
    lines = [f"module {mod_name}"]
    # USE statements must precede any declaration (F2018 8.2.3); the
    # kind/length parameters they import are referenced by the declarations
    # below (e.g. ``INTEGER(LONG) :: ERR`` with LONG from PENTIUM_II_KIND).
    for stmt in unit.get("body", []):
        if isinstance(stmt, dict) and stmt.get("__type__") == "UseStmt":
            u = _use_stmt_to_fortran(stmt)
            if u:
                lines.append("  " + u)
    lines.append("  implicit none")
    # Module-level variable declarations and derived type definitions — the
    # stub .mod must carry them or a still-Fortran consumer's
    # ``USE mod, ONLY: var`` / ``USE mod, ONLY: TYPE(var)`` fails to compile
    # ("Symbol 'err' referenced at (1) not found in module").
    for stmt in unit.get("body", []):
        if not isinstance(stmt, dict):
            continue
        if stmt.get("__type__") == "TypeDeclaration":
            t = _type_decl_to_fortran(stmt)
            if t:
                lines.append(t)
        elif stmt.get("__type__") == "Declaration":
            d = _module_decl_to_fortran(stmt)
            if d:
                lines.append(d)
    lines.append("contains")
    for proc in unit.get("contains", []):
        ptype = proc.get("__type__", "")
        pname = proc.get("name", "")
        params = proc.get("params", [])
        body = proc.get("body", [])
        param_types = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                attrs = stmt.get("attributes", [])
                intent = ""
                for attr in attrs:
                    a = attr.upper()
                    if a in ("INTENT_IN", "INTENT(IN)"): intent = "intent(in)"
                    elif a in ("INTENT_OUT", "INTENT(OUT)"): intent = "intent(out)"
                    elif a in ("INTENT_INOUT", "INTENT(INOUT)"): intent = "intent(inout)"
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if vn: param_types[vn] = (vt, intent)
        param_decls = []
        for p in params:
            pn = p.get("name", "").lower()
            pt, pi = param_types.get(pn, ("", ""))
            if pt: param_decls.append(f"    {pt}, {pi} :: {pn}" if pi else f"    {pt} :: {pn}")
        pnames = ", ".join(p["name"] for p in params)
        if ptype == "Subroutine":
            lines += ["", f"  subroutine {pname}({pnames})"] + param_decls + [f"  end subroutine {pname}"]
        elif ptype == "Function":
            ret = proc.get("return_type", "")
            h = f"  {ret} function {pname}({pnames})" if ret else f"  function {pname}({pnames})"
            lines += ["", h] + param_decls + [f"  end function {pname}"]
    lines += [f"end module {mod_name}", ""]
    return _wrap_fortran_lines("\n".join(lines))


def _collect_module_metadata(parse_result):
    """Collect source paths, parse-ok set, and module stubs from parse_result.

    Returns ``(source_paths, file_parse_ok, module_stubs)``.
    """
    source_paths = []
    file_parse_ok = set()
    module_stubs: Dict[str, str] = {}
    for fi in parse_result.get("files", []):
        sp = fi.get("source_path", "")
        if fi.get("status") == "ok":
            source_paths.append(sp)
            file_parse_ok.add(sp)
        for unit in fi.get("units", []):
            if unit.get("__type__") == "Module":
                stub = _generate_module_stub(unit)
                module_stubs[unit.get("name", "").lower()] = stub
    return source_paths, file_parse_ok, module_stubs

def _write_output_files(emitted, inplace, src_dir_map, output_dir,
                        failed_sources):
    """Write emitted .cpp/.h files; returns (result_files, outputs)."""
    result_files = []
    outputs = []
    for sp, src in emitted.items():
        if sp in failed_sources:
            continue  # failed file → fallback header only (see below)
        base = os.path.splitext(os.path.basename(sp))[0]
        cpp_src, hdr_src = src["cpp"], src["h"]

        if not inplace:
            os.makedirs(os.path.join(output_dir, os.path.dirname(base)), exist_ok=True)
            p_cpp = os.path.join(output_dir, f"{base}.cpp")
            p_h = os.path.join(output_dir, f"{base}.h")
        else:
            p_cpp = os.path.join(src_dir_map.get(base, ""), f"{base}.cpp")
            p_h = os.path.join(src_dir_map.get(base, ""), f"{base}.h")

        with open(p_cpp, "w") as f: f.write(cpp_src); outputs.append(p_cpp)
        with open(p_h, "w") as f: f.write(hdr_src); outputs.append(p_h)
        line_map = src.get("map")
        if line_map:
            p_map = os.path.join(os.path.dirname(p_cpp), f"{base}.map.json")
            with open(p_map, "w") as f:
                json.dump(line_map, f, indent=1)
            outputs.append(p_map)

        result_files.append({
            "file": f"{base}.cpp", "header": f"{base}.h",
            "cpp_source": cpp_src, "header_source": hdr_src,
        })
    return result_files, outputs

def _write_fallback_headers(errors, output_dir, outputs):
    """Write fallback headers for failed files (no .cpp produced)."""
    if not errors:
        return
    from src.steps.step_fallback import _fallback_header, _scan_source, _rel_output_path
    for sp, err in errors:
        print(f"  [WARN] {sp}: {err}", file=sys.stderr)
        rel_base = _rel_output_path(sp)
        hdr_path = os.path.join(output_dir, f"{rel_base}.h")
        os.makedirs(os.path.dirname(hdr_path), exist_ok=True)
        func_names = _scan_source(sp)
        with open(hdr_path, "w") as f:
            f.write(_fallback_header(os.path.basename(sp), func_names))
        outputs.append(hdr_path)
        print(f"  [FAIL] {rel_base}.cpp — generator error, no .cpp produced",
              file=sys.stderr)
    print(f"  [F2C_ERROR] {len(errors)} conversion error(s)", file=sys.stderr)

def _write_shared_headers(shared, output_dir, outputs):
    """Write shared runtime header files."""
    for fname, content in shared.items():
        p = os.path.join(output_dir, fname)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(content); outputs.append(p)

def _write_module_stubs(module_stubs, output_dir, outputs):
    """Write F90 module stubs (generated from AST before pipeline ran)."""
    for mname, stub in module_stubs.items():
        stub_path = os.path.join(output_dir, f"{mname}_stub.f90")
        os.makedirs(os.path.dirname(stub_path), exist_ok=True)
        with open(stub_path, "w") as f: f.write(stub); outputs.append(stub_path)


def _module_stub_flags(fc, int8, real8):
    """Fortran compiler flags for module-stub compilation.

    The ``.mod`` declares the module's INTEGER/REAL kinds, so it must be
    compiled with the same kind flags as the build's Fortran sources or a
    still-Fortran consumer mismatches (e.g. "passed INTEGER(8) to
    INTEGER(4)").  Returns ``(module_dir_flag, flags)``.
    """
    if fc == "ifort":
        flags = (["-i8"] if int8 else []) + (["-r8"] if real8 else [])
        return "-module", flags
    flags = ["-fdefault-integer-8"] if int8 else []
    if real8:
        # gfortran -r8 promotes DOUBLE PRECISION to 16-byte binary128;
        # -fdefault-double-8 keeps it at 8 bytes to match f2c_double
        # (see src/runtime/common.h).
        flags += ["-fdefault-real-8", "-fdefault-double-8"]
    return "-J", flags


def _compile_module_stubs(module_stubs, output_dir, fc, outputs, int8, real8):
    """Compile the generated F90 module stubs into Fortran ``.mod`` files.

    A MODULE that is converted to C++ no longer passes through the Fortran
    compiler, so its ``.mod`` — the declaration form still-Fortran consumers
    read via ``USE`` — would no longer be emitted and every such consumer
    fails to compile ("Cannot open module file ... .mod").  The stub written
    by ``_write_module_stubs`` is the module's Fortran declaration; compiling
    it here keeps the converted unit's output contract complete for Fortran
    consumers (the C++ analogue of the ``.mod`` is the generated ``.h``).

    The ``.mod`` lands next to the stub (``<output_dir>/<mname>.mod``),
    which is on the include path of mixed F/C++ targets consuming deepf2c's
    output directory, so a native Fortran file that ``USE``s the converted
    module resolves it without any build-system rewiring.

    Stubs are compiled in rounds: one converted module's stub may ``USE``
    another converted module (``gap_module_use_derived_type_transitive``:
    desc_mod USEs types_mod), so a stub whose dependency .mod is not yet
    emitted compiles in a later round once the dependency succeeded.  A
    stub whose dependencies never materialize (unknown module, cyclic
    USE) stays failed and is reported once at the end.
    """
    if not module_stubs:
        return
    compiler = shutil.which(fc)
    if compiler is None:
        print(f"  [WARN] {fc} not found on PATH — cannot generate module .mod files",
              file=sys.stderr)
        return
    module_flag, flags = _module_stub_flags(fc, int8, real8)
    pending = list(module_stubs)
    last_err = {}
    while pending:
        remaining = []
        progressed = False
        for mname in pending:
            stub_path = os.path.join(output_dir, f"{mname}_stub.f90")
            obj_path = os.path.join(output_dir, f"{mname}_stub.o")
            try:
                subprocess.run(
                    [compiler, "-c", stub_path] + flags +
                    [module_flag, output_dir, "-o", obj_path],
                    check=True, capture_output=True, text=True)
            except (OSError, subprocess.CalledProcessError) as e:
                # The stub is a declaration only; a failed compile must not
                # abort the whole conversion — retried next round in case a
                # dependency .mod appears, and surfaced at the end if it
                # never does (the Fortran consumer then reports the missing
                # .mod at build time with a clearer diagnostic).
                last_err[mname] = e
                remaining.append(mname)
                continue
            finally:
                if os.path.exists(obj_path):
                    os.remove(obj_path)
            mod_path = os.path.join(output_dir, f"{mname}.mod")
            if os.path.exists(mod_path):
                outputs.append(mod_path)
            progressed = True
        if not progressed:
            break
        pending = remaining
    for mname in pending:
        print(f"  [WARN] module stub compile failed for {mname}: {last_err.get(mname, 'unknown error')}",
              file=sys.stderr)

def _run_pipeline_and_report(work_dir, output_dir, parse_result, source_paths,
                             int8, real8, fc, fno_automatic,
                             stop_after=None, pass_filter=None,
                             bisect_limit=None, debug_pipeline=False,
                             source_map=False, dump_ir=False):
    """Run the full pass pipeline and report diagnostics; returns (ctx, dc)."""
    from src.passes.infrastructure import PassContext
    from src.passes.pipeline_def import create_full_pipeline
    from src.diagnostics import SourceMap
    from src.compile_commands import FileCompileFlags
    config = {
        "int_width": 8 if int8 else 4, "real_width": 8 if real8 else 4,
        "name_suffix": "_", "fortran_compiler": fc, "saveall": fno_automatic,
        "source_map": source_map,
    }
    ctx = PassContext.from_config(config)
    ctx.work_dir = work_dir
    ctx.output_dir = output_dir
    ctx.file_flags = {
        fi.get("id"): FileCompileFlags.from_dict(fi.get("flags", {}))
        for fi in parse_result.get("files", [])
        if fi.get("flags")
    }
    pipeline = create_full_pipeline()
    pipeline.stop_after = stop_after
    pipeline.pass_filter = pass_filter
    pipeline.bisect_limit = bisect_limit
    if debug_pipeline:
        pipeline.debug = True
        pipeline.debug_dir = os.path.join(output_dir, "pass_dumps")
        pipeline.dump_ir = dump_ir
    try:
        # fail_fast=False: a per-file lowering/validation failure must not
        # abort the whole batch — EmitPass still runs and emits every file
        # that converted successfully.
        pipeline_result = pipeline.run(ctx, parse_result, fail_fast=False)
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"  [F2C_ERROR] Pipeline crashed: {e}", file=sys.stderr)
        raise StepError(f"Pipeline crashed: {e}") from e

    # parse_result is no longer needed — pipeline has ctx.hir_units
    del parse_result

    dc = pipeline_result.diagnostics
    if dc.has_errors:
        sm = SourceMap(root_dirs=[os.path.dirname(p) for p in source_paths
                                  if os.path.dirname(p)])
        print(dc.report(source=sm), file=sys.stderr)

    n_implicit = sum(len(v) for v in ctx.implicit_types.values())
    n_entries = sum(len(v) for v in ctx.entry_info.values())
    n_symbols = len(ctx.global_symbols)
    print(f"  [HIR] {n_symbols} symbols, {n_implicit} implicit vars, {n_entries} entry points")
    return ctx, dc


def _collect_emitted_and_errors(ctx, source_paths, file_parse_ok):
    """Collect emitted sources, shared headers, and conversion errors."""
    emitted = ctx._emitted
    shared = ctx._shared_headers
    lower_errors = getattr(ctx, "_lower_errors", None) or []
    errors = list(lower_errors)
    # Files that produced no output — log as errors
    for sp in source_paths:
        if sp not in emitted and sp in file_parse_ok:
            errors.append((sp, "no output from pipeline"))
    return emitted, shared, errors


def _init_run(work_dir, output_dir, inplace):
    """Load manifest, build source-dir map, and prepare output directory."""
    manifest = read_json(work_dir, "manifest.json")
    src_dir_map = {}
    for e in manifest.get("files", []):
        base = os.path.splitext(os.path.basename(e.get("path", "")))[0]
        src_dir_map[base] = os.path.dirname(e.get("path", ""))
    if not inplace:
        os.makedirs(output_dir, exist_ok=True)
    _bundle_runtime(output_dir)
    return src_dir_map


def run_transpile(work_dir, output_dir,
                 parse_result=None,
                 int8=False, real8=False,
                 fno_automatic=False, fc="gfortran",
                 inplace=False, stop_after=None, pass_filter=None,
                 bisect_limit=None, debug_pipeline=False,
                 source_map=False, dump_ir=False) -> dict:
    if not hasattr(run_transpile, "_log_setup"):
        setup_logging(work_dir, "step6_transpile")
        run_transpile._log_setup = True

    if parse_result is None: parse_result = read_json(work_dir, "parse.json")
    src_dir_map = _init_run(work_dir, output_dir, inplace)

    # ── Pre-pipeline: collect metadata and generate module stubs ──
    source_paths, file_parse_ok, module_stubs = _collect_module_metadata(
        parse_result)

    ctx, dc = _run_pipeline_and_report(
        work_dir, output_dir, parse_result, source_paths, int8, real8, fc,
        fno_automatic, stop_after=stop_after, pass_filter=pass_filter,
        bisect_limit=bisect_limit, debug_pipeline=debug_pipeline,
        source_map=source_map, dump_ir=dump_ir)

    # ── Emitted source text (already produced by EmitPass in pipeline) ──
    emitted, shared, errors = _collect_emitted_and_errors(
        ctx, source_paths, file_parse_ok)
    # HIR pre-lowering gate errors (H007 name resolution / H008 expression
    # typing) are per-unit integrity failures: never emit a buildable but
    # semantically-wrong .cpp for a unit whose HIR failed the gate.  Each
    # gate diagnostic carries its unit's source file, so only the AFFECTED
    # files fail — other files in the batch keep their per-file independence
    # (audit 3.5; review finding 3).
    gate_by_file = {}
    for d in dc.errors():
        if d.code not in ("H007", "H008"):
            continue
        sp = d.location.file if d.location else ""
        gate_by_file.setdefault(sp, []).append(d.message)
    if gate_by_file:
        for sp, msgs in gate_by_file.items():
            if sp and sp in file_parse_ok:
                errors.append((sp, "HIR gate: " + "; ".join(msgs[:2])))

    # ── Write output files ──
    failed_sources = {sp for sp, _ in errors}
    result_files, outputs = _write_output_files(
        emitted, inplace, src_dir_map, output_dir, failed_sources)

    # ── Per-file fallback: failed files get a header only, no .cpp ──
    _write_fallback_headers(errors, output_dir, outputs)

    # ── Shared headers ──
    _write_shared_headers(shared, output_dir, outputs)

    # ── Module stubs (generated from AST BEFORE pipeline ran) ──
    _write_module_stubs(module_stubs, output_dir, outputs)

    # ── Module .mod files (compile the stubs so still-Fortran consumers of a
    # converted MODULE can resolve it via USE) ──
    _compile_module_stubs(module_stubs, output_dir, fc, outputs, int8, real8)

    result = {"files": result_files, "shared": shared,
              "diagnostics": dc.to_json()}
    write_json(work_dir, "generate.json", result)
    n_ok = len(result_files)
    n_err = len(errors)
    print(f"Generated {n_ok} file(s), {n_err} error(s), {len(outputs)} output(s)")
    return result



def main() -> None:
    p = argparse.ArgumentParser(description="Step 6: Generate C++ code")
    p.add_argument("--work-dir", default=".f2c_work")
    p.add_argument("--output-dir", default=".f2c_output")
    p.add_argument("--inplace", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--int8", action="store_true")
    p.add_argument("--real8", action="store_true")
    p.add_argument("--fno-automatic", action="store_true")
    p.add_argument("--source-map", action="store_true",
                   help="Emit #line source-mapping directives in generated C++")
    p.add_argument("--fc", default="gfortran")
    args = p.parse_args()
    run_transpile(work_dir=args.work_dir, output_dir=args.output_dir,
        int8=args.int8, real8=args.real8,
        fno_automatic=args.fno_automatic, fc=args.fc, inplace=args.inplace,
        source_map=args.source_map)


if __name__ == "__main__":
    main()
