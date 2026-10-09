"""Conditional-compilation BRANCH SCOPE — which steps this file's build compiles.

A C-preprocessor conditional group is a SCOPE (author's ruling, 2026-10-08):
the Fortran text a build compiles is *that build's branch* ∪ *the text outside
every group*, and two branches are never visible to each other.  The emitted
C++ keeps every branch verbatim — the branch cut belongs to the C++ compiler
(``step2_preproc``'s contract, never reversed) — but the ANALYSIS before it is
single-valued: a symbol table holds one entry per name in a scope, and a
per-name fact (a PARAMETER's value, a module variable's type) that is read from
a branch this build does not compile answers for a program the build is not
building.

``json_kinds.F90`` is the measured case: every branch of the ``IK`` chain
declares ``integer, parameter :: IK = ...``, the build's own branch (the
``#else``) says ``int32``, and alforce folded the FIRST branch's ``int8``
instead — 1 byte, where gfortran/ifort have 4.  The generic specific's dummy
was typed 1 byte against a 4-byte actual, nothing matched, the reference stayed
untyped and the unit produced no ``.cpp`` (H008).

This module answers the one question that separates the branches: **does this
file's build compile this source line?**  It is answered by the mechanism the
reference build itself uses — the preprocessor, over the file's own macro state
(the ``-D``/``-U`` set the protocol recorded for this file, the same
``defines`` ``step2_preproc._active_macros`` reads its macro table from).  The
emitted-side cut is never taken from it: only the analysis is told what the
build compiles, so a build that defines the macro still gets the other branch
in the generated C++, exactly as it does today (``c7506749``'s contract).

Assigned once, where the directives are still visible as text:

    step2_preproc   the final text (all branches intact) → :func:`compiled_lines`
    step3_parse     attaches the line set to the file's parse result
    ast_to_hir      marks every HIR step with it (``HirStmt.compiled``)
    a fold          asks :func:`is_compiled` before reading a declaration
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import FrozenSet, Optional, Sequence, Set

#: The directive that opens a conditional group.  A file without one has no
#: branch scope at all, and every step of it is compiled.
_CONDITIONAL = re.compile(r'^[ \t]*#[ \t]*(if|ifdef|ifndef)\b', re.M)
_LINEMARKER = re.compile(r'^#\s+(\d+)(?:\s+"([^"]*)")?\s*$')


def has_conditional_directives(text: str) -> bool:
    """True when *text* opens a conditional-compilation group at all."""
    return _CONDITIONAL.search(text) is not None


def is_compiled(stmt: object) -> bool:
    """Does this file's build compile *stmt*'s source line?

    The reader every per-name fold shares: ``HirStmt.compiled`` is ``False``
    only for a statement inside a branch this file's build does not compile
    (``src/hir/nodes.py``), and that statement declares nothing of the program
    being built — a PARAMETER value, a module variable's type or array-ness, a
    type-bound binding read from it would answer for a program that is not
    being built, which is exactly the defect this scope exists to prevent
    (``json_kinds``' ``IK`` read from the ``#ifdef INT8`` branch).  ``None``
    (nothing to decide — no conditional group in the file, or a statement the
    answer cannot name, such as one a later pass synthesized) counts as
    compiled, so a file without conditional compilation is unaffected.
    """
    return getattr(stmt, "compiled", None) is not False


def compiled_lines(text: str, filepath: str,
                   defines: Sequence[str] = (),
                   include_dirs: Sequence[str] = (),
                   is_fixed: bool = False) -> Optional[FrozenSet[int]]:
    """The 1-based lines of *text* this file's build compiles, or ``None``.

    ``None`` means "cannot answer" — no conditional group in *text*, no
    usable preprocessor, the preprocessor refuses the text, an ``#include``
    was expanded (the line markers then describe another file), or the
    numbering does not line up with *text*.  Every caller then keeps the
    behaviour it had before this existed: the analysis sees every branch.
    ``None`` is the only answer that is safe to guess at; a wrong line set
    would silently drop code the build does compile.

    The driver is gfortran, the same one ``step2_preproc._active_macros``
    reads the macro table from and for the same reason: ``-dM`` is
    gcc's/gfortran's spelling and no other driver's dump has been measured.
    Asking a different driver than the one whose predefines feed the macro
    table would be two models of one build.  With no gfortran there is no
    answer here.

    ``-E`` prints one line marker per source line it steps over, so a marker's
    number IS the source's line number and a line is compiled exactly when a
    marker was followed by content for it.  ``is_fixed`` picks the temp file's
    extension so the driver applies the format rules the real build applies.
    """
    if not has_conditional_directives(text):
        return None
    if not shutil.which("gfortran"):
        return None
    # The source's own directory is on the include path implicitly — the
    # compilers resolve ``#include "..."`` there and CMake Fortran targets put
    # the source dir on -I (``step2_preproc.preprocess_file`` adds it for the
    # same reason).  Without it the run fails on a file whose ``#include`` is
    # a sibling, and the answer degrades to "cannot tell".
    include_dirs = list(include_dirs)
    source_dir = os.path.dirname(os.path.abspath(filepath))
    if source_dir not in include_dirs:
        include_dirs.insert(0, source_dir)
    fd, tmp = tempfile.mkstemp(suffix=".F" if is_fixed else ".F90")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        proc = subprocess.run(
            ["gfortran", "-cpp", "-E"] + list(defines)
            + [f"-I{d}" for d in include_dirs] + [tmp],
            capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if proc.returncode != 0:
        return None
    lines = text.split("\n")
    total = len(lines) - 1 if text.endswith("\n") else len(lines)
    compiled: Set[int] = set()
    cur: Optional[int] = None
    for out in proc.stdout.split("\n"):
        marker = _LINEMARKER.match(out)
        if marker:
            name = marker.group(2)
            if name and not name.startswith("<") \
                    and os.path.basename(name) != os.path.basename(tmp):
                return None  # an #include was expanded: another file's numbering
            cur = int(marker.group(1))
            continue
        if cur is None:
            continue
        if out.strip():
            if cur > total:
                return None
            # A directive the output carries must be where *text* has it: the
            # numbering is only trusted while it is demonstrably this file's.
            if out.lstrip().startswith("#") \
                    and out.strip() != lines[cur - 1].strip():
                return None
            compiled.add(cur)
        cur += 1
    if cur is None or not 0 <= cur - 1 - total <= 1:
        return None
    return frozenset(compiled)
