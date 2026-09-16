"""What sources a CMake tree names, and how the mixed-build overlay respells them.

The mixed build makes the overlay the tree CMake reads: a converted stem's
``.f`` is gone (``_apply_cpp_replacement`` deleted it) and its ``.cpp`` sits in
its place, so every CMake source list that named the ``.f`` must name the
``.cpp`` instead.  A list that still names the deleted ``.f`` is fatal for the
WHOLE project at configure time —

    CMake Error at SRC/CMakeLists.txt:538 (add_library):
      Cannot find source file: .../INSTALL/dsecnd_INT_ETIME.f
      No SOURCES given to target: lapack_obj

— not for the one target that named it, which is why a stem can report
BUILD_FAIL with no compiler error anywhere.

Every respelling here is ONE rule:

    use the converted ``.cpp`` when the tree holds one, the Fortran spelling
    otherwise

and the module applies it at the two places a source spelling can be written
down.  The difference between them is not style, it is what the text exposes.

**Literal spellings — the token pass.**  ``../INSTALL/dlamch.f``, ``slaswp.f``,
``TESTING/EIG``'s 348 names: the file is named outright, so the tree answers the
rule directly and the token is replaced by whichever sibling sits beside the
CMake file that wrote it (a relative token resolves against that file's
directory, which is what keeps ``BLAS/SRC/lsame.f`` distinct from
``INSTALL/lsame.f``).  Nothing is appended and nothing is deleted: the lists,
macros and targets LAPACK wrote stay exactly as written, and the converted
source simply becomes a source of the target that already named it.  The pass
is a *re-derivation*, not a one-way edit — it reads the tree on every run, so a
stem that leaves the converted set gets its Fortran token back (an append-only
edit left ``ilaver.cpp`` pointing at a file that no longer existed).

**Variable values — the configure-time guard.**  A value such as

    set(DSECOND_SRC ${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.f)

does NOT name the file: its last component is ``${TIME_FUNC}.f``, and
``TIME_FUNC`` is what LAPACK's ``CMAKE/CheckTimeFunction.cmake`` probe answers
at CONFIGURE time.  LAPACK splices two of these into its source lists —
``${SECOND_SRC}`` into SCLAUX (``SRC/CMakeLists.txt``:64) and ``${DSECOND_SRC}``
into DZLAUX beside the literal ``../INSTALL/dlamch.f`` (:85) — so a converted
stem reached that way is reached by a value the token pass cannot read, while
the sibling the EDD loop has not reached yet is reached the same way and must
be left alone.

Resolving the value statically cannot close that, and guessing is worse than
leaving it.  The expansion's answer decides which of ``second_NONE.f``,
``second_INT_ETIME.f``, ... the value names, and any shape test
(``INSTALL/dsecnd_*.cpp``) can pick a spelling the configure then cannot
satisfy — failing the very build it meant to save.

So the rule is applied where the expansion is known: at configure time, by CMake
itself.  A ``set()`` whose value reaches a Fortran source through an expansion
gets a guard emitted beside it::

    set(DSECOND_SRC ${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.f)
    # deepf2c: the overlay holds this source as C++ when it converted.
    if(EXISTS "${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.cpp"
       AND NOT EXISTS "${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.f")
      set(DSECOND_SRC "${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.cpp")
    endif()

The condition **is** the rule — converted sibling present, Fortran sibling gone
— evaluated where the name finally exists.  The original line is left verbatim,
so the variable keeps its definition and its enclosing block, and the guard
reads as CMake and sits where a CMake reader looks for the value.  Both legs of
the live case come out right without this module knowing which one it is looking
at: the converted stem's ``.f`` was deleted from the overlay, so the guard's
first half holds and the target names the ``.cpp``; its unconverted sibling still
has its ``.f``, so the guard leaves the value alone.  The guard is also why a
stem that LEAVES the converted set needs no undo — the next configure
re-evaluates it against the tree and the restored ``.f`` turns the condition
false again, where a spelling decided in Python would have to be re-derived on
every batch.

Two boundaries of the guard, both deliberate:

* it needs an expansion to be worth emitting at all.  A value that is already a
  literal spelling (``set(ALLAUX ilaenv.f ieeeck.f)``) is the token pass's case,
  and a second mechanism for it would be a parallel route to the same text.
* it applies to a value that is ONE spelling.  A value holding several
  (``set(SRCS a.f b.f)``) is a list, its elements cannot be told apart from the
  whitespace that separates them, and no live site has that shape: in all of
  LAPACK the only two variable-mediated sources are ``${SECOND_SRC}`` and
  ``${DSECOND_SRC}``, both single values set once in the top-level file, and
  every other Fortran source in LAPACK's CMake files is a literal token.

Which files to visit is derived, never enumerated.  A new subdirectory, a
``_64`` mirror generated into the build tree, a source list assembled through a
macro — each is a file no hand-kept list of directories would have covered.

What counts as a Fortran source is not this module's question either: the
conversion pipeline's own classifier (``src/pipeline_utils.is_fortran_file``) is
the authority for "will the pipeline convert this file?", and the two must agree
exactly.  A narrower tuple here (``.f77`` was the difference) would answer "not
Fortran" for a file the pipeline happily converts: the CMake pass would leave
its token as ``.f`` while ``_apply_cpp_replacement`` deleted that file from the
overlay — the whole-project configure failure this module exists to prevent,
reached by the one extension the two tables disagreed on.  So the predicate is
imported, not restated.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from src.pipeline_utils import is_fortran_file

__all__ = ['is_fortran_source', 'cmake_files_naming_sources',
           'ensure_cxx_enabled', 'rewrite_fortran_sources']


def is_fortran_source(p: Path) -> bool:
    """Does the pipeline convert a source spelled *p*?  See the module docstring."""
    return is_fortran_file(str(p))


# A source token as a CMake file spells it: a relative path (possibly
# ``../INSTALL/x.f``) ending in a Fortran extension or ``.cpp``, not preceded by
# a word character or ``.``/``-`` so ``myfunc.f`` inside a longer token is not
# mistaken for a file, and followed by end-of-line, whitespace or ``)`` so a
# prefix of a longer name does not match either.
_SRC_TOKEN = re.compile(
    r'(?<![\w./-])(?P<name>(?:\.\./)*[A-Za-z0-9_][A-Za-z0-9_./+-]*?)'
    r'\.(?P<ext>cpp|f90|F90|f95|F95|f03|F03|f08|F08|f77|F77|for|FOR|f|F)'
    r'(?=$|[\s)])')

# A ``set(VAR value)`` command written on ONE line.  A value that spans lines is
# a list of spellings rather than one, and the guard is about a single spelling;
# ``[^)\n]*`` is what keeps the match on one line, and ``(?:#[^\n]*)?$`` lets the
# line carry a trailing comment (the guard goes after the whole line).
_SET_COMMAND = re.compile(
    r'^[ \t]*set[ \t]*\((?P<body>[^)\n]*)\)[ \t]*(?:#[^\n]*)?$', re.MULTILINE)

# The expansion that makes a value unreadable: the character before the
# extension is ``}``, not a name.
_EXPANSION = '${'

_F2C_INCLUDE_BEGIN = '# ── deepf2c runtime include (managed block) ──'
_F2C_INCLUDE_END = '# ── end deepf2c runtime include ──'


def cmake_files_naming_sources(overlay_dir: Path) -> list[Path]:
    """Every CMakeLists.txt that names a source this pass may respell.

    Derived from the tree, not from a hand-kept list of directories: LAPACK
    names sources in BOTH ``SRC/`` (ALLAUX / SLASRC / ...) and ``INSTALL/``
    (``add_executable(testversion ilaver.f LAPACK_version.f)``), and a new
    subdirectory would be missed by an enumeration.

    Detection is per FILE, not per line: ``set(SEIGTST`` is followed by the
    file names on the next lines, so requiring a source on the same line as the
    command missed ``TESTING/EIG`` entirely (its 348 converted sources were then
    never rewritten and configure failed on every one of them).

    **A file counts when it names a ``.f`` OR a ``.cpp`` source.**  Testing only
    for Fortran made this selection the inverse of what the pass needs:
    :func:`rewrite_fortran_sources` is bidirectional — it must be able to turn
    ``srotmg.cpp`` back into ``srotmg.f`` when that stem leaves the converted set
    — but a file it had already rewritten to ``.cpp`` no longer contained a
    Fortran token, so it dropped out of this list and could never be corrected
    again.  Exactly two files sat in that state (``BLAS/SRC`` and ``BLAS/TESTING``)
    and they are where the bisect died:

        CMake Error at BLAS/SRC/CMakeLists.txt:121 (add_library):
          Cannot find source file: srotmg.cpp

    **A file also counts when it defines a variable-mediated source**, the shape
    the token pass cannot read at all (see :func:`_variable_sources`): a corpus
    whose sources are ALL reached that way would otherwise never be visited, and
    the guard that exists for exactly that shape would never be emitted.  The
    predicate here is the one the guard itself uses, so the two cannot drift.
    """
    out: list[Path] = []
    for cmake in sorted(overlay_dir.rglob('CMakeLists.txt')):
        try:
            text = cmake.read_text(errors='replace')
        except OSError:
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith('#'):
                continue
            for tok in s.split():
                tok = tok.strip('()"')
                if tok.startswith('$'):
                    continue
                if is_fortran_source(Path(tok)) or tok.endswith('.cpp'):
                    out.append(cmake)
                    break
            else:
                continue
            break
        else:
            if _variable_sources(text):
                out.append(cmake)
    return out


def ensure_cxx_enabled(cmake: Path) -> None:
    """Make sure *cmake* enables C++ before its targets are defined.

    Enabled immediately AFTER ``project()``, unconditionally.  Three traps,
    all measured:

      * Replacing the first ``enable_language(Fortran)`` is wrong — that
        occurrence sits inside ``if(BLAS_LIBRARIES)``, so C++ was enabled only
        when the caller supplied their own BLAS; with the bundled reference
        BLAS CMake failed with "cannot determine linker language for target:
        f2c_generated".
      * Appending it at the END of the file is also wrong — ``project(...)``
        seals the language set, and a late ``enable_language`` leaves
        ``CMAKE_CXX_COMPILE_OBJECT`` unset ("Error required internal CMake
        variable not set").
      * Applying it only to the top-level file is wrong for a subdirectory
        that is its OWN ``project(... <langs>)`` (``INSTALL`` is
        ``project(TIMING Fortran)``): its generated C++ object library then
        has no CXX compile rule, and the top-level ``try_compile`` into it
        fails with the same missing-variable error.

    Placement after ``project()`` is the one spot that is both unconditional
    and early enough; it covers every target defined below it in that file.

    A file with NO ``project()`` of its own is a subdirectory of a parent
    that already enabled C++ — ``add_subdirectory(BLAS/SRC)`` inherits it.
    Adding one there is both useless and wrong: the bare
    ``enable_language(CXX)`` written at the top of a subdirectory file lands
    BEFORE any ``project()`` in scope and CMake rejects it.
    """
    text = cmake.read_text()
    if 'enable_language(CXX)' in text:
        return
    # The `project()` must not be one belonging to an enclosing scope, so
    # only a directive in THIS file counts.
    m = re.search(r'^[ \t]*project\s*\([^)]*\)', text, re.MULTILINE)
    if not m:
        return
    text = (text[:m.end()] +
            '\n\n# ── deepf2c overlay: enable C++ for the generated sources ──\n'
            'enable_language(CXX)' + text[m.end():])
    cmake.write_text(text)


def names_converted_source(cmake: Path) -> bool:
    """True when *cmake* names a converted ``.cpp`` source.

    This is a property of the FILE, not of a rewrite, and the distinction is
    the whole point: :func:`rewrite_fortran_sources` is idempotent, so on a
    re-run it reports zero respellings for a file that already says ``.cpp``
    — which is every file, because the overlay persists across builds
    (``_ensure_overlay`` only copies the corpus when the overlay is absent).
    Reading "did I change something" as "does this file name a conversion"
    left every subdirectory without the runtime include path after the first
    build, which is exactly the state the path exists to fix.

    A ``.cpp`` reference in a LAPACK CMake file IS a converted source: the
    corpus is pure Fortran, so the overlay only ever writes ``.cpp`` where a
    stem converted.  Matched as a whole token or as a suffix of one, because
    the variable-mediated form embeds it — ``set(DSECOND_SRC
    ${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.cpp)`` — and that form
    is the one the top-level file uses.
    """
    for line in cmake.read_text(errors='replace').splitlines():
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        for tok in s.split():
            tok = tok.strip('()"')
            if tok.endswith('.cpp'):
                return True
    return False


def ensure_runtime_include(cmake: Path, runtime_dir: Path,
                           extra_includes: list[Path] | None = None) -> None:
    """Give *cmake* the headers its own converted sources include.

    A CMake file that names a converted source must be compilable ON ITS OWN,
    because that is how LAPACK reaches three of them.  ``INSTALL/`` is its own
    ``project(TIMING Fortran)`` and ``CheckTimeFunction`` probes it with the
    second form of ``try_compile`` — ``(RES <bindir> <srcdir> <project>
    <target>)`` — which configures that subdirectory as a TOP-LEVEL project.
    A nested ``project()`` does not inherit the enclosing file's
    ``include_directories``, so the include path the overlay states once at the
    root is invisible there and the probe's compile died on the first line:

        CMakeConfigureLog.yaml:
          Run Build Command(s): ninja -v secondtst_INT_ETIME
          [1/5] /usr/bin/c++ -o .../second_INT_ETIME.cpp.o -c \
                .../INSTALL/second_INT_ETIME.cpp
          .../INSTALL/second_INT_ETIME.cpp:7:10: fatal error:
            runtime/common.h: No such file or directory

    LAPACK uses that probe to CHOOSE its timing function, so the failure moved
    the choice: the pure-Fortran origin lands on ``TIME_FUNC=INT_ETIME`` and
    the overlay fell through to the next candidate, ``INT_CPU_TIME``.  The
    overlay was silently building a different configuration from the
    reference — a comparison the whole all-cpp bisect rests on.  It also left
    the four probed stems with no object, so ``_stem_compiled_as_cpp``
    answered False for conversions that were fine and ``find_bad_apples``
    aborted rather than record a clean batch.

    Placed after ``project()`` for the reason :func:`ensure_cxx_enabled`
    documents: that is the one spot both unconditional and early enough to
    cover every target the file defines.  A file with no ``project()`` of its
    own inherits the parent's directories, so nothing is added — the injection
    is per-file exactly because the builds are per-file.

    Applied unconditionally by the caller, and it strips any earlier block
    before deciding: the rewrite below it is bidirectional (a stem leaving
    the converted set turns its ``.cpp`` token back into ``.f``), so a file
    can STOP naming a conversion, and a block that only ever grew would
    linger and leave the overlay disagreeing with the state table.
    """
    text = cmake.read_text()
    if _F2C_INCLUDE_BEGIN in text:
        start = text.index(_F2C_INCLUDE_BEGIN)
        end = text.index(_F2C_INCLUDE_END) + len(_F2C_INCLUDE_END)
        text = text[:start].rstrip('\n') + '\n' + text[end:].lstrip('\n')
    if not names_converted_source(cmake):
        cmake.write_text(text)
        return
    m = re.search(r'^[ \t]*project\s*\([^)]*\)', text, re.MULTILINE)
    if not m:
        cmake.write_text(text)
        return
    paths = [runtime_dir] + list(extra_includes or [])
    spelled = ' '.join(f'"{str(p).replace(chr(92), "/")}"' for p in paths)
    block = (f'\n\n{_F2C_INCLUDE_BEGIN}\n'
             '# Added by deepf2c: this file names a converted source, and it\n'
             '# may be configured on its own (try_compile), which does not\n'
             '# inherit the enclosing include_directories.\n'
             f'include_directories({spelled})\n'
             f'{_F2C_INCLUDE_END}')
    cut = m.end()
    marker = 'enable_language(CXX)'
    tail = text[cut:]
    if marker in tail:
        cut = text.index(marker, cut) + len(marker)
    cmake.write_text(text[:cut] + block + text[cut:])


def rewrite_fortran_sources(cmake: Path, corpus_root: Path) -> int:
    """Point every Fortran source this file names at its converted ``.cpp``.

    Two passes over one text, in this order: the literal tokens
    (:func:`_rewrite_tokens`) and then the variable values
    (:func:`_guard_variable_sources`).  Both apply the same rule — the converted
    sibling when the tree holds one — at the two levels of knowledge the text
    allows; see the module docstring.

    *corpus_root* is the untouched corpus the overlay was copied from, and is
    only needed by the restore fallback below (the overlay has lost the file).

    **Rewrite in place, do not delete + glob.**  The deleted-then-globbed
    design compiled the generated C++ into an ``f2c_generated`` object library
    that nothing ever linked, so the converted objects could not reach the
    targets that needed them; and it could not handle a source list that is
    assembled through a CMake macro (``TESTING/EIG`` builds its 348 sources
    via ``add_eig_executable``/``set(...)``), which is why hundreds of
    "Cannot find source file" errors appeared at once.

    Returns the number of respellings, which the caller logs: it is also the
    caller's signal that the file changed and must be written.
    """
    out, count = _rewrite_tokens(cmake.read_text(), cmake.parent, corpus_root)
    out, guarded = _guard_variable_sources(out)
    count += guarded
    if count:
        cmake.write_text(out)
    return count


def _rewrite_tokens(text: str, base_dir: Path,
                    corpus_root: Path) -> tuple[str, int]:
    """Respell every literal source token *text* names (see module docstring).

    Locality matters: a token is rewritten only when the ``.cpp`` sits beside the
    CMake file that names it (relative tokens such as ``../INSTALL/x.f`` resolve
    against that file's directory).  ``lsame.f`` in ``BLAS/SRC`` is NOT rewritten
    just because ``lsame`` converted somewhere else.
    """
    count = 0

    def _sub(m: re.Match) -> str:
        nonlocal count
        name = m.group('name')
        if Path(name).suffix:
            return m.group(0)       # already carries a directory/dot form
        # The name may be a relative path (``../INSTALL/sroundup_lwork``), so
        # both spellings are looked for in the directory the token names —
        # resolved against the CMake file that wrote it — not always beside
        # that file.
        token_dir = (base_dir / Path(name).parent).resolve()
        stem = Path(name).name
        cpp = token_dir / f'{stem}.cpp'
        fsrc = _fortran_sibling(token_dir, stem)
        if cpp.is_file() and fsrc is None:
            want = f'{name}.cpp'
        elif fsrc is not None:
            want = f'{name}{fsrc.suffix}'
        else:
            # Neither spelling is beside the CMake file.  The overlay can be
            # left this way by an earlier run (a .cpp applied and then
            # retired without the .f coming back, which is the state this
            # fix exists for): the token still names one of them, so resolve
            # it against the corpus tree and bring the file in, rather than
            # leaving CMake to fail on a name that cannot be satisfied.
            placed = _restore_pristine_into(token_dir, stem, corpus_root)
            if placed is None:
                return m.group(0)
            want = f'{name}{placed.suffix}'
        if want != m.group(0):
            count += 1
        return want

    return _SRC_TOKEN.sub(_sub, text), count


def _set_commands(text: str) -> list[tuple[int, int, str, str]]:
    """Every single-line ``set(VAR value)`` in *text*: span, variable, value.

    The one place a ``set()`` command is read, so the guard and the file
    selection above cannot disagree about what a site is.  The value is
    unquoted — the spelling is what matters, and the guard re-quotes what it
    writes.  A command whose line carries a trailing comment still matches; the
    caller inserts after the whole line.
    """
    out: list[tuple[int, int, str, str]] = []
    for m in _SET_COMMAND.finditer(text):
        parts = m.group('body').strip().split(None, 1)
        if len(parts) != 2:
            continue
        var, value = parts
        if len(value) > 1 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        out.append((m.start(), m.end(), var, value))
    return out


def _variable_sources(text: str) -> list[tuple[str, str, str]]:
    """The ``set()`` sites whose value reaches a Fortran source unreadably.

    Returns ``(variable, value, suffix)`` for every ``set()`` whose value
    (a) contains an expansion, (b) is ONE spelling, and (c) ends in a Fortran
    extension.  Both the guard and the file selection in
    :func:`cmake_files_naming_sources` read this, so a file can never be
    selected by a rule the guard does not apply.

    A value with no expansion is left to the token pass: it names its file
    outright, and respelling it here as well would be a second route to the same
    text.
    """
    out: list[tuple[str, str, str]] = []
    for _, _, var, value in _set_commands(text):
        if _EXPANSION not in value:
            continue
        if not value or re.search(r'\s', value):
            continue        # a list of spellings, not one
        path = Path(value)
        if is_fortran_source(path):
            out.append((var, value, path.suffix))
    return out


def _guard_variable_sources(text: str) -> tuple[str, int]:
    """Give every variable-mediated source the configure-time choice.

    The guard is emitted immediately after the ``set()`` line it belongs to, at
    that line's own indentation, so it stays inside whatever block the original
    command sits in and reads as part of the definition.  Emitting it is
    idempotent by inspection: a site that already carries its guard is skipped,
    and a guard never needs removing — it decides from the tree on every
    configure, in both directions.
    """
    sites = {(var, value): suffix
             for var, value, suffix in _variable_sources(text)}
    if not sites:
        return text, 0
    out: list[str] = []
    last = 0
    count = 0
    commands = _set_commands(text)
    for i, (start, end, var, value) in enumerate(commands):
        suffix = sites.get((var, value))
        if suffix is None:
            continue
        converted = f'{value[: -len(suffix)]}.cpp'
        # The guard, if this site already carries one, is between this command
        # and the next: the emitted guard's own ``set()`` is the next command,
        # and its value is a ``.cpp``, so it is not a site itself.
        window_end = commands[i + 1][0] if i + 1 < len(commands) else len(text)
        if _guard_present(text[end:window_end], converted):
            continue
        # ``[ \t]*`` matches at every position, including an indentation of
        # none, so the group is this line's indentation and never absent.
        indent_m = re.match(r'[ \t]*', text[start:])
        indent = indent_m.group(0) if indent_m is not None else ''
        out.append(text[last:end])
        out.append(
            f'\n{indent}# deepf2c overlay: this source is C++ where it converted.'
            f'\n{indent}if(EXISTS "{converted}" AND NOT EXISTS "{value}")'
            f'\n{indent}  set({var} "{converted}")'
            f'\n{indent}endif()')
        last = end
        count += 1
    if not count:
        return text, 0
    out.append(text[last:])
    return ''.join(out), count


def _guard_present(window: str, converted: str) -> bool:
    """Does *window* already hold the guard for *converted*?

    Keyed on the condition's own first line, which names the converted spelling
    exactly — so a guard for another value, or an unrelated ``if(EXISTS ...)``
    the corpus wrote itself, is not mistaken for this one.
    """
    return f'if(EXISTS "{converted}" AND NOT EXISTS "' in window


def _restore_pristine_into(directory: Path, name: str,
                           corpus_root: Path) -> Path | None:
    """Copy the corpus's Fortran source for *name* into *directory*.

    Used when a CMake file names a source that the overlay has lost
    entirely — a stem whose ``.cpp`` was applied and then retired, with the
    original ``.f`` never copied back (see ``_restore_overlay_stem``).
    Returns the file placed, whose suffix is the spelling the token takes
    (the corpus may carry ``.f``, ``.f90``, ``.F90``, ...), or ``None``.
    """
    stem = Path(name).name
    matches = [p for p in corpus_root.rglob(f'{stem}.[fF]*')
               if p.is_file() and is_fortran_source(p)]
    if len(matches) > 1:
        # Prefer the one whose directory mirrors this CMake file's own path
        # below the overlay root, so two `lsame.f` (BLAS/SRC and INSTALL)
        # each resolve to their own.  The overlay lives outside the corpus
        # tree (build_lapack/curr/src_overlay/<same layout>), so the path
        # below the overlay is the key to match on.
        rel_dir = _below_overlay(directory)
        if rel_dir is not None:
            for p in matches:
                if str(p.parent).endswith(str(rel_dir)):
                    matches = [p]
                    break
    if len(matches) != 1:
        return None
    dst = directory / matches[0].name
    if not dst.exists():
        shutil.copy2(matches[0], dst)
    return dst


def _below_overlay(directory: Path) -> Path | None:
    """*directory*'s path below the ``src_overlay`` root, if it is under one."""
    parts = directory.parts
    if 'src_overlay' in parts:
        i = parts.index('src_overlay')
        rest = parts[i + 1:]
        return Path(*rest) if rest else Path('.')
    return None


def _fortran_sibling(directory: Path, name: str) -> Path | None:
    """The Fortran source *name* refers to in *directory*, if any."""
    base = Path(name).name
    for p in directory.glob(f'{base}.[fF]*'):
        if p.is_file() and is_fortran_source(p):
            return p
    for p in directory.glob(f'{base}.[fF]'):
        if p.is_file() and is_fortran_source(p):
            return p
    return None
