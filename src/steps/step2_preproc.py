#!/usr/bin/env python3
"""
Step 2: PREPROCESS — Fortran source preprocessing.

PYTHONPATH is inherited from the pipeline runner (run_pipeline.py).
"""
from __future__ import annotations

import sys
import os
import re
import shutil
import subprocess

import argparse
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from src.pipeline_utils import (
    LIVE_MODEL_LIMIT, read_json, write_json, write_json_gz, shard_filename,
    setup_logging,
)
from src.compile_commands import FileCompileFlags
from src.hir.source_normalization import (
    FixedFormNormalizerState, FreeFormNormalizerState,
    MappedFixedLogicalLine, MappedFreeLogicalLine,
    _FIXED_FORM_COL_WIDTH, _is_cpp_directive, _is_fixed_format,
    _is_inside_hollerith, _strip_inline_comment,
    _is_inside_string, _join_fixed_format, _join_fixed_format_mapped,
)
from src.hir import branch_scope
from src.hir.guards import GuardArena
from src.hir.semantic_values import GuardID
from src.hir.source_model import SourceToken
from src.hir.source_event_builder import (
    build_source_event_bundle,
    external_macro_candidates_from_operation_sets,
    source_event_bundle_to_data,
    source_token_dag_to_data,
    token_dag_from_source_bundle,
)
from src.hir.semantic_values import FileID, SourceID
from src.hir.source_model import MacroCandidateSourceKind


#: How many macro-expansion passes to run before giving up.  A body that
#: names another macro needs more than one; a self-referential one never
#: settles, and this is what stops it (see :func:`_expand_macros`).
_MACRO_EXPANSION_PASSES = 12


def _extract_quoted_filename(text: str) -> Optional[str]:
    """Extract the quoted file name from an include directive's tail.

    Handles both single and double quotes (``'file'`` / ``"file"``).
    """
    for q in ("'", '"'):
        if q in text:
            parts = text.split(q)
            if len(parts) >= 3:
                return parts[1]
    return None


def _parse_include_line(line: str) -> Optional[Tuple[str, bool]]:
    """Parse an INCLUDE / #include directive line.

    Returns ``(filename, search_source_dir)`` or None when the line is
    not an include directive.  ``search_source_dir`` is True for the
    Fortran ``INCLUDE 'file'`` statement and the cpp quoted
    ``#include "file"`` form (search the source file's directory first,
    then the include dirs); False for the cpp angle-bracket
    ``#include <file>`` form (include dirs only, mirroring the C
    preprocessor).  ``#include`` must be expanded at preprocessing time
    because the included file holds Fortran code — passing it through to
    the generated C++ (as the other ``#`` directives are) would make g++
    compile Fortran syntax and duplicate MAIN__/main units.
    """
    stripped = line.strip()
    if not stripped:
        return None
    if stripped.upper().startswith("INCLUDE "):
        # Fortran INCLUDE statement: file name is a quoted character
        # constant (single or double quotes).
        fname = _extract_quoted_filename(stripped[8:].strip())
        return (fname, True) if fname else None
    if stripped.startswith("#"):
        # C preprocessor directive — only the #include form is expanded
        # here; #ifdef/#define/... stay verbatim for the C++ compiler.
        rest = stripped[1:].lstrip()
        if not rest.upper().startswith("INCLUDE"):
            return None
        rest = rest[len("INCLUDE"):].strip()
        if not rest:
            return None
        if rest.startswith("<"):
            end = rest.find(">")
            if end <= 0:
                return None
            fname = rest[1:end].strip()
            return (fname, False) if fname else None
        fname = _extract_quoted_filename(rest)
        return (fname, True) if fname else None
    return None


def _resolve_include_line(line: str, source_dir: str, include_dirs: List[str]) -> Optional[str]:
    """Resolve an INCLUDE / #include line to the full path of the included file.

    Returns the resolved path as a string, or None if not found.
    """
    parsed = _parse_include_line(line)
    if parsed is None:
        return None
    fname, search_source_dir = parsed

    # Search order: source dir first (Fortran INCLUDE and cpp quoted
    # #include), then include dirs.  The preprocess_file entry point puts
    # the source file's own directory at the head of include_dirs, so the
    # angle-bracket form (include dirs only, mirroring the C preprocessor)
    # still resolves sibling files — matching the real build, where the
    # Fortran compiler's include path covers the source directory.
    candidates = []
    if search_source_dir:
        candidates.append(os.path.join(source_dir, fname))
    for d in include_dirs:
        candidates.append(os.path.join(d, fname))

    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None



def _macro_table_from_source(text: str) -> Set[str]:
    """The macro NAMES *text* itself declares via ``#define``.

    The expansion is restricted to these, and that restriction is what makes
    it safe.  The compiler's macro dump (see :func:`_active_macros`) also
    lists every built-in it defines — ``linux``, ``unix``, ``i386`` — and
    those are ordinary identifiers in Fortran: expanding them would rewrite a
    variable named ``linux`` into ``1``.  A name the source declares is one
    the author asked the preprocessor to substitute.
    """
    names: Set[str] = set()
    for line in text.split("\n"):
        stripped = line.lstrip()
        if not stripped.startswith("#"):
            continue
        m = re.match(r'#\s*define\s+([A-Za-z_]\w*)', stripped)
        if m:
            names.add(m.group(1))
    return names


def _active_macros(filepath: str, fc: str, defines: List[str],
                   include_dirs: List[str]) -> Dict[str, Tuple[Optional[List[str]], str]]:
    """The macros this file's OWN build had in force, from the compiler.

    ``-E -dM`` prints the macro table as it stands at the end of the
    translation unit, which is precisely the question being asked: the
    compiler has already evaluated the ``#ifdef``s around each ``#define``,
    so a macro defined inside a branch this build did not take is simply
    absent, and one defined differently per branch arrives with the branch's
    own body.

    Reading it from the compiler rather than evaluating the conditions here
    is what keeps the two from disagreeing: the branch THIS build selected is
    the branch the preprocessor is asked about, and the answer is the one the
    build itself used.  (Measured on 016: ``json_macros.inc`` defines
    ``MAYBEWRAP(PROCEDURE)`` as ``PROCEDURE , wrap_/**/PROCEDURE`` under
    ``USE_UCS4`` and as plain ``PROCEDURE`` otherwise; with the corpus's own
    ``-DINT32 -DREAL64`` the dump returns the plain one.)

    Returns ``{name: (params, body)}`` — *params* is ``None`` for an
    object-like macro and a (possibly empty) list for a function-like one.
    An empty result means "no table", and the caller then leaves the text
    alone rather than guessing.
    """
    # ``-dM`` is gcc's/gfortran's spelling; another driver's macro dump has
    # not been measured, so this is asserted rather than assumed.  The driver
    # NAMED is tried first — for a corpus that is the compiler its build ran,
    # whose predefines decide the branches.  When that driver is not
    # installed, the one that IS here is what will preprocess this text, so
    # it is asked instead; with neither, there is no table and no expansion.
    import shutil
    driver = fc if 'gfortran' in os.path.basename(fc).lower() else ''
    if not driver or not shutil.which(fc):
        driver = 'gfortran' if shutil.which('gfortran') else ''
    if not driver:
        return {}
    cmd = [driver, '-cpp', '-E', '-dM']
    cmd += list(defines)
    cmd += [f'-I{d}' for d in include_dirs]
    cmd.append(filepath)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"[WARN] {filepath}: macro table unavailable ({e}); "
              f"directives left as written", file=sys.stderr)
        return {}
    if proc.returncode != 0:
        return {}
    table: Dict[str, Tuple[Optional[List[str]], str]] = {}
    for line in proc.stdout.split("\n"):
        if not line.startswith("#define "):
            continue
        m = re.match(r'#define\s+([A-Za-z_]\w*)(\(([^)]*)\))?\s?(.*)$',
                     line, re.S)
        if not m:
            continue
        name, params, body = m.group(1), m.group(3), m.group(4)
        if params is None:
            table[name] = (None, body)
        else:
            names = [p.strip() for p in params.split(',') if p.strip()]
            table[name] = (names, body)
    return table


def _expand_macros_once(text: str,
                        table: Dict[str, Tuple[Optional[List[str]], str]]
                        ) -> Tuple[str, bool]:
    """One expansion pass over *text*; ``(new_text, changed)``.

    Directives, comments and string literals are stepped over rather than
    rewritten: a ``#define`` line is the macro's own text, and an occurrence
    inside a literal or a comment is not a use.  That is the whole reason
    this is a scanner and not ``str.replace`` — ``replace`` would rewrite
    ``'MAYBEWRAP'`` in a string and the macro's own definition line.
    """
    out: List[str] = []
    changed = False
    for line in text.split("\n"):
        if _is_cpp_directive(line.lstrip()):
            out.append(line)
            continue
        rebuilt, hit = _expand_line(line, table)
        changed = changed or hit
        out.append(rebuilt)
    return "\n".join(out), changed


def _expand_line(line: str,
                 table: Dict[str, Tuple[Optional[List[str]], str]]
                 ) -> Tuple[str, bool]:
    """Expand macro uses in one non-directive line."""
    out: List[str] = []
    i = 0
    n = len(line)
    changed = False
    while i < n:
        ch = line[i]
        if ch in "'\"":
            j = i + 1
            while j < n:
                if line[j] == ch:
                    if j + 1 < n and line[j + 1] == ch:
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(line[i:j])
            i = j
            continue
        if ch == '!':
            out.append(line[i:])
            break
        if ch.isalpha() or ch == '_':
            j = i
            while j < n and (line[j].isalnum() or line[j] == '_'):
                j += 1
            name = line[i:j]
            if name not in table:
                out.append(name)
                i = j
                continue
            params, body = table[name]
            if params is None:
                out.append(body)
                changed = True
                i = j
                continue
            # Function-like: a use is the name followed by ``(``.
            k = j
            while k < n and line[k] in ' \t':
                k += 1
            if k >= n or line[k] != '(':
                out.append(name)
                i = j
                continue
            args, end = _read_macro_args(line, k)
            if args is None:
                out.append(name)
                i = j
                continue
            out.append(_substitute(params, args, body))
            changed = True
            i = end
            continue
        out.append(ch)
        i += 1
    return ''.join(out), changed


def _read_macro_args(line: str, open_at: int) -> Tuple[Optional[List[str]], int]:
    """The comma-separated arguments of a use starting at ``line[open_at]``.

    Returns ``(args, index_after_close)``, or ``(None, ...)`` when the
    parentheses do not balance on this line — a use spanning a fixed-form
    continuation is left alone rather than half-consumed.
    """
    depth = 0
    args: List[str] = []
    cur: List[str] = []
    i = open_at
    n = len(line)
    while i < n:
        ch = line[i]
        if ch in "'\"":
            q = ch
            cur.append(ch)
            i += 1
            while i < n:
                cur.append(line[i])
                if line[i] == q:
                    if i + 1 < n and line[i + 1] == q:
                        cur.append(line[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == '(':
            depth += 1
            if depth == 1:
                i += 1
                continue
        elif ch == ')':
            depth -= 1
            if depth == 0:
                args.append(''.join(cur))
                return args, i + 1
        elif ch == ',' and depth == 1:
            args.append(''.join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    return None, open_at


def _substitute(params: List[str], args: List[str], body: str) -> str:
    """*body* with each parameter replaced by its argument, token-wise."""
    if not params:
        return body
    mapping = dict(zip(params, args))
    out: List[str] = []
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch.isalpha() or ch == '_':
            j = i
            while j < n and (body[j].isalnum() or body[j] == '_'):
                j += 1
            tok = body[i:j]
            out.append(mapping.get(tok, tok))
            i = j
            continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _expand_macros(text: str, table: Dict[str, Tuple[Optional[List[str]], str]]
                   ) -> str:
    """Expand *text* to a fixed point (bounded by :data:`_MACRO_EXPANSION_PASSES`).

    A body may name another macro, and a macro may be defined in terms of
    itself; the bound is what turns the second case into a stop rather than a
    hang, and a fixed point is what stops the first one early.
    """
    for _ in range(_MACRO_EXPANSION_PASSES):
        text, changed = _expand_macros_once(text, table)
        if not changed:
            break
    return text


def _inline_includes(text: str, filepath: str,
                     include_dirs: List[str]) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """Resolve and inline INCLUDE directives in preprocessed text.

    Nested includes are expanded recursively (a .inc may itself
    ``INCLUDE``/#include another file) with a chain-based cycle guard —
    the C preprocessor's nested-``#include`` semantics are the authority.
    The previous single-level pass left an inner directive verbatim in the
    preprocessed text (gap_preproc_nested_include).

    An include directive that cannot be resolved at conversion time is
    handled by directive kind:

    - a C-preprocessor ``#include`` is a CONVERSION ERROR.  A Fortran
      ``#include`` carries Fortran code that must be inlined for the
      translation to be complete; an unresolvable one means the include
      path is misconfigured (the original Fortran build compiles only
      because its ``-I`` resolves the file).  Silently dropping it would
      emit a ``.cpp`` that calls undefined symbols (MYSTRAN
      PRINT_BUILD_INFO BUILD_FAIL).  The unresolved directive is recorded
      in ``unresolved_includes`` so the file is marked conversion-FAILED
      instead of silently producing a broken translation unit.
    - a Fortran ``INCLUDE`` statement is KEPT verbatim: it is a language
      construct the parser/semantic layer must still see.

    Returns (new_text, included_file_infos, unresolved_includes) where
    included_file_infos is a list of dicts with keys: included_path,
    resolved_path; unresolved_includes is a list of the raw directive lines
    that could not be resolved.
    """
    source_dir = os.path.dirname(os.path.abspath(filepath))
    # One entry per INCLUDE that was expanded: ``resolved_path`` plus the
    # included text on success, or ``error`` when the file could not be read
    # (see the directive-kind rules below).  Its value type is therefore the
    # union of those, not the ``Dict[str, str]`` a uniform reading suggests.
    resolved: List[Dict[str, Any]] = []
    unresolved: List[str] = []

    def _inline_lines(lines: List[str], chain: Set[str]) -> List[str]:
        out: List[str] = []
        for line in lines:
            if _parse_include_line(line) is None:
                # Not an include directive (INCLUDE statement or cpp
                # #include) — keep the line verbatim.
                out.append(line)
                continue
            inc_path = _resolve_include_line(line, source_dir, include_dirs)
            if not inc_path:
                if line.lstrip().startswith("#"):
                    # Unresolvable cpp #include — conversion error (the
                    # original Fortran build's -I would resolve it).
                    unresolved.append(line.strip())
                    continue
                # Unresolvable Fortran INCLUDE statement — keep verbatim.
                out.append(line)
                continue
            abs_inc = os.path.abspath(inc_path)
            if abs_inc in chain:
                # include cycle (A includes B includes A) — stop; keep the
                # directive rather than loop forever.
                out.append(line)
                continue
            try:
                with open(inc_path, "r", encoding="utf-8", errors="surrogateescape") as f:
                    inc_text = f.read()
                # Normalize line endings
                inc_text = inc_text.replace("\r\n", "\n").replace("\r", "\n")
                resolved.append({
                    "resolved_path": inc_path,
                    "content": inc_text,
                })
                inc_lines = inc_text.split("\n")
                # Strip trailing empty line from inc_lines (the file may or may not
                # end with a newline — the split produces a trailing '' for files
                # that end with '\n')
                if inc_lines and inc_lines[-1] == '':
                    inc_lines = inc_lines[:-1]
                out.extend(_inline_lines(inc_lines, chain | {abs_inc}))
            except (OSError, IOError) as e:
                # If include file can't be read, keep the original line
                resolved.append({
                    "resolved_path": None,
                    "error": str(e),
                })
                out.append(line)
        return out

    new_lines = _inline_lines(text.split("\n"), set())
    return "\n".join(new_lines), resolved, unresolved


def preprocess_file(filepath: str, include_dirs: Optional[List[str]] = None,
                     fc: str = "gfortran",
                     fixed_format: Optional[bool] = None,
                     defines: Optional[List[str]] = None) -> dict:
    """Preprocess a single Fortran file.

    *fc*: Fortran compiler name.  Controls column-72 padding in fixed-format
    string continuation: gfortran preserves trailing spaces (standard F77),
    ifort strips them only when compiled without ``-fpp`` preprocessing.

    *defines*: the macro operations this unit's BUILD used (``-DNAME``,
    ``-UNAME``), as recorded on the protocol's preprocess edge.  They decide
    which branch's ``#define`` is in force, so a macro table read without them
    can return a definition the build never used.
    """
    if include_dirs is None:
        include_dirs = []
    # The source file's own directory is part of the include search path:
    # compilers resolve INCLUDE / '#include "..."' there implicitly, and
    # CMake Fortran targets put CMAKE_CURRENT_SOURCE_DIR on -I, so an
    # angle-bracket '#include <GEN.inc>' of a sibling generated .inc
    # resolves too.  Without it the directive passes through into the
    # generated C++ and g++ compiles the Fortran-syntax .inc (MYSTRAN
    # PRINT_BUILD_INFO BUILD_FAIL).
    source_dir = os.path.dirname(os.path.abspath(filepath))
    if source_dir not in include_dirs:
        include_dirs = [source_dir] + include_dirs

    with open(filepath, "r", encoding="utf-8", errors="surrogateescape") as f:
        raw_text = f.read()

    fpp = _detect_fpp(raw_text)

    # 1. Normalize line endings
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    # 2. For fixed-format files, join continuation lines into logical lines
    #    (so string literals spanning multiple continuation lines are complete)
    is_fixed = (_is_fixed_format(filepath) if fixed_format is None
                else fixed_format)
    if is_fixed:
        joined = _join_fixed_format(lines, fc=fc, fpp=fpp)
        text = "".join(joined)

    # 3. Resolve INCLUDE directives (inline included files)
    text, included_files, unresolved_includes = _inline_includes(
        text, filepath, include_dirs)

    # 3b. C preprocessor CONDITIONAL directives are carried VERBATIM into
    # the generated C++ and the C++ compiler performs the branch cut.  That
    # is the contract: alforce does not evaluate the conditions itself.
    #
    # There used to be an evaluator here that dropped a group whose
    # condition was decidable over an EMPTY macro set (``#ifdef X`` ->
    # false, ``#ifndef X`` -> true, ``defined(X)`` -> false).  It was added
    # because passing a guard through alone broke ``iparam2stage.F`` — but
    # the cause was NOT passthrough: dropping the guard's ``#endif`` is
    # (see the note on the removed evaluator in git history).  Evaluating
    # conditions also silently deletes the branch, so a caller that defines
    # the macro gets the other branch's value: for
    # ``#ifdef F2C_TEST_MACRO / v = 42 / #else / v = 7 / #endif`` with the
    # macro defined, gfortran prints 42 and the converted code printed 7.
    # Both defects are gone: the guards are emitted whole, and the lexer no
    # longer reads a directive's column 6 as a continuation marker
    # (``_next_is_fixed_continuation``).

    # 3c. FUNCTION-LIKE and OBJECT-LIKE MACROS are expanded to the definition
    # the BUILD's compiler had in force.  This is Fortran-side semantics that
    # nothing downstream can repair: ``generic,public :: get =>
    # MAYBEWRAP(json_file_get_object)`` is not valid Fortran until the macro
    # is expanded (016), so a parser that receives the name unexpanded loses
    # the whole generic binding — and the C++ compiler cannot cover for it,
    # because the text it would have to preprocess is Fortran.
    #
    # CONDITIONAL directives (``#if``/``#ifdef``/``#else``/``#endif``) are
    # NOT evaluated and NOT consumed here: every branch is kept, and the
    # C++ compiler performs the branch cut on the emitted text — if a branch
    # is live and a name in it does not exist, that compiler reports it.  The
    # macro table is read from the compiler (``-E -dM``) rather than by
    # evaluating conditions here, which is what lets the two coexist: the
    # table already reflects the branch the build took, while the text keeps
    # all of them.
    macro_table: Dict[str, Tuple[Optional[List[str]], str]] = {}
    if "#define" in text:
        declared = _macro_table_from_source(text)
        if declared:
            active = _active_macros(filepath, fc, list(defines or ()),
                                    include_dirs)
            macro_table = {k: v for k, v in active.items() if k in declared}
    if macro_table:
        text = _expand_macros(text, macro_table)

    # 4. Detect encoding (simplified: assume utf-8 or ascii)
    encoding = "ascii"
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        encoding = "utf-8"

    # 5. Record includes (from the final resolved text, after inlining).
    includes = _collect_include_names(text)

    # 5b. Which lines THIS FILE'S BUILD compiles (author's ruling: a
    # conditional group is a scope — one branch ∪ the text outside it, the
    # branches never visible to each other).  The emitted C++ keeps every
    # branch verbatim and the C++ compiler cuts it; the ANALYSIS must be told
    # the answer, or a per-name fold reads a branch this build does not
    # compile and answers for a program that is not being built — measured:
    # ``json_kinds.F90`` declares ``IK`` in every branch, the build's own
    # branch says ``int32``, and the FIRST branch's ``int8`` (1 byte) won, so
    # a generic specific's dummy was typed against a mismatch and the unit
    # produced no .cpp (H008).  ``None`` = cannot answer → every branch is
    # analysed, exactly as before (see src/hir/branch_scope.py).
    compiled_lines = branch_scope.compiled_lines(
        text, filepath, defines=list(defines or ()),
        include_dirs=include_dirs, is_fixed=is_fixed)
    compiled = None if compiled_lines is None else sorted(compiled_lines)

    # 6. Generate line map (output line → source info).
    line_map = _build_line_map(text, filepath)

    return {
        "preprocessed_text": text,
        "includes": includes,
        "line_map": line_map,
        "encoding": encoding,
        "included_files": included_files,
        "unresolved_includes": unresolved_includes,
        # The build's own branch scope, as source line numbers of
        # ``preprocessed_text`` (empty = no conditional compilation).
        "compiled_lines": compiled,
        "warnings": [],
        "format": "fixed" if is_fixed else "free",
        # An unresolvable cpp #include is a conversion error: the original
        # Fortran build's -I resolves it, so alforce is missing an include
        # dir.  Mark the file so downstream marks it F2C_FAIL instead of
        # silently emitting a .cpp that calls undefined symbols.
        "status": "error" if unresolved_includes else "ok",
    }


def _detect_fpp(raw_text: str) -> bool:
    """Detect whether ifort -fpp preprocessing applies.

    ifort's -fpp rewrites the column-72 filler of a continued character
    context as a ``$`` marker that participates in the literal/Hollerith
    value.  Files compiled WITHOUT preprocessing (Fortran_PREPROCESS OFF,
    declared via the NEEDS_NO_PREPROCESS marker in a comment line) follow
    ifort's native behaviour instead: the filler is ignored.  gfortran
    always preserves the filler, so fpp only matters for ifort.
    """
    for line in raw_text.split("\n"):
        if line[:1] in 'Cc*!' and 'NEEDS_NO_PREPROCESS' in line:
            return False
    return True


def _collect_include_names(text: str) -> List[str]:
    """Collect INCLUDE names from the resolved text (after inlining)."""
    includes = []
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.upper().startswith("INCLUDE "):
            parts = stripped.split("'")
            if len(parts) >= 3:
                includes.append(parts[1])
    return includes


def _build_line_map(text: str, filepath: str) -> List[Dict[str, Any]]:
    """Build the output-line → source-info mapping."""
    line_map = []
    for i in range(1, len(text.split("\n")) + 1):
        line_map.append({
            "output_line": i,
            "source_file": filepath,
            "source_line": i,
        })
    return line_map


def run_preproc(
    work_dir: str,
    include_dirs: Optional[List[str]] = None,
    fc: str = "gfortran",
    force: bool = False,
    live_models_out: Optional[Dict[str, Tuple[Any, Any]]] = None,
    persist_checkpoints: bool = True,
) -> Dict[str, Any]:
    """Preprocess all discovered files and write preproc.json.

    Heavy per-file source token DAG payloads go to ``preproc_shards/`` (one
    compressed shard per file) when *persist_checkpoints* is set or when the
    project is too large to keep every live model in memory; ``preproc.json``
    itself stays a lightweight manifest.
    """
    setup_logging(work_dir, "step2_preproc")

    manifest = read_json(work_dir, "manifest.json")
    manifest_files = manifest["files"]
    preproc: Dict[str, Any] = {
        "step": "preproc",
        "checkpoints_saved": bool(persist_checkpoints),
        "files": [],
    }
    resolved_inc = list(include_dirs or [])
    shard_dir = Path(work_dir) / "preproc_shards"
    shutil.rmtree(shard_dir, ignore_errors=True)
    keep_live = live_models_out is not None
    spill = persist_checkpoints or (
        keep_live and len(manifest_files) > LIVE_MODEL_LIMIT)

    for idx, finfo in enumerate(manifest_files):
        filepath = finfo["path"]
        if not os.path.exists(filepath):
            print(f"WARNING: File not found: {filepath}", file=sys.stderr)
            continue

        bundle_obj, dag_obj, is_free = _resolve_and_build_models(
            finfo, resolved_inc, fc)
        entry: Dict[str, Any] = {
            "id": finfo["id"],
            "source_path": str(filepath),
            "flags": finfo.get("flags", {}),
            "format": "free" if is_free else "fixed",
        }
        if spill:
            shard_rel = f"preproc_shards/{shard_filename(idx, str(finfo['id']))}"
            write_json_gz(
                work_dir, shard_rel,
                {"source_token_dag": source_token_dag_to_data(dag_obj)})
            entry["shard_path"] = shard_rel
        if keep_live and (persist_checkpoints or not spill):
            assert live_models_out is not None
            live_models_out[str(finfo["id"])] = (bundle_obj, dag_obj)
        preproc["files"].append(entry)

    write_json(work_dir, "preproc.json", preproc)
    print(f"Preprocessed {len(preproc['files'])} file(s)")
    return preproc


def main() -> None:
    parser = argparse.ArgumentParser(description="Step 2: Preprocess Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--include-dir", action="append", default=[],
                        help="Additional directory to search for INCLUDE files (may be repeated)")
    parser.add_argument("--fc", default="gfortran",
                        help="Fortran compiler (gfortran: keep column-72 padding; ifort: strip)")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()
    run_preproc(args.work_dir, include_dirs=list(args.include_dir), fc=args.fc, force=args.force)


def _resolve_and_build_models(
    finfo: Dict[str, Any], include_dirs: List[str], default_fc: str,
) -> Tuple[Any, Any, bool]:
    """Resolve per-file flags/includes and build the live bundle, DAG and format flag."""
    filepath = str(finfo["path"])
    flags = FileCompileFlags.from_dict(finfo.get("flags", {}))
    resolved_include_dirs = list(include_dirs)
    for directory in flags.include_dirs:
        if directory not in resolved_include_dirs:
            resolved_include_dirs.append(directory)
    fc = flags.compiler if finfo.get("flags") else default_fc
    return _build_source_models(
        filepath, resolved_include_dirs, fc=fc,
        fixed_format=flags.fixed_format,
        candidate_records=finfo.get("external_macro_candidate_sets", []))


def _build_preproc_file_record(
    finfo: Dict[str, Any], include_dirs: List[str], default_fc: str,
    *, live_models_out: Optional[Dict[str, Tuple[Any, Any]]] = None,
) -> Dict[str, Any]:
    """Construct the default step-2 record only from raw source inputs."""
    filepath = str(finfo["path"])
    bundle_obj, dag_obj, is_free = _resolve_and_build_models(
        finfo, include_dirs, default_fc)
    if live_models_out is not None:
        live_models_out[str(finfo["id"])] = (bundle_obj, dag_obj)
    return {
        "id": finfo["id"],
        "source_path": filepath,
        "flags": finfo.get("flags", {}),
        "format": "free" if is_free else "fixed",
        "source_token_dag": source_token_dag_to_data(dag_obj),
    }


def _build_source_token_dag_data(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
) -> Dict[str, object]:
    """Build just the token DAG for callers that need the narrow artifact."""
    _bundle, dag = _build_source_models_data(
        filepath, include_dirs, fc=fc, fixed_format=fixed_format,
        candidate_records=candidate_records)
    return dag


def _build_source_models(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
) -> Tuple[Any, Any, bool]:
    """Build the live SourceEventBundle, SourceTokenDAG, and is_free flag from raw source."""
    with open(filepath, "r", encoding="utf-8", errors="surrogateescape") as stream:
        raw_text = stream.read()
    records = candidate_records if isinstance(candidate_records, list) else []
    operation_sets: List[Tuple[str, ...]] = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("malformed external macro candidate record")
        operations = record.get("operations", [])
        if not isinstance(operations, list) or any(
                not isinstance(operation, str) for operation in operations):
            raise ValueError("malformed external macro operation set")
        operation_sets.append(tuple(operations))

    arena = GuardArena()
    source_file_id = FileID((os.path.normcase(os.path.realpath(filepath)),))
    source_id = SourceID(("source-file", *source_file_id.key))
    source_kind = MacroCandidateSourceKind.COMPILE_COMMANDS
    source_path = ""
    source_digest = ""
    complete = bool(records) and all(
        record.get("candidate_universe_complete") is True
        for record in records if isinstance(record, dict))
    if records and isinstance(records[0], dict):
        first_record = records[0]
        candidate_source_kind = first_record.get("candidate_source_kind")
        if candidate_source_kind == "explicit_input":
            source_kind = MacroCandidateSourceKind.EXPLICIT_INPUT
        elif candidate_source_kind == "unknown":
            source_kind = MacroCandidateSourceKind.UNKNOWN
        source_path = str(first_record.get("candidate_source_path", ""))
        source_digest = str(first_record.get("candidate_source_digest", ""))
    candidates = external_macro_candidates_from_operation_sets(
        source_id, tuple(operation_sets), arena,
        source_kind=source_kind, source_path=source_path,
        source_digest=source_digest,
        candidate_universe_complete=complete,
    )

    def resolve_include(name: str, including_path: str) -> Optional[str]:
        return _resolve_include_line(
            f'#include "{name}"', os.path.dirname(including_path), include_dirs)

    def load_source(path: str) -> Optional[str]:
        try:
            with open(path, "r", encoding="utf-8", errors="surrogateescape") as stream:
                return stream.read()
        except OSError:
            return None

    is_fixed = fixed_format if fixed_format is not None else _is_fixed_format(filepath)
    bundle = build_source_event_bundle(
        raw_text, filepath, resolve_include, load_source,
        external_macro_candidates=candidates, guard_arena=arena,
        external_macro_candidate_universe_complete=complete,
        fixed_form=is_fixed,
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=fixed_format, fc=fc, fpp=_detect_fpp(raw_text))
    is_free = not is_fixed
    return bundle, dag, is_free


def _build_source_models_data(
    filepath: str,
    include_dirs: List[str],
    *,
    fc: str,
    fixed_format: Optional[bool],
    candidate_records: object,
) -> Tuple[Dict[str, object], Dict[str, object]]:
    """Build the guarded source token DAG from raw source and manifest inputs."""
    bundle, dag, _is_free = _build_source_models(
        filepath, include_dirs, fc=fc, fixed_format=fixed_format,
        candidate_records=candidate_records)
    return source_event_bundle_to_data(bundle), source_token_dag_to_data(dag)


if __name__ == "__main__":
    main()
