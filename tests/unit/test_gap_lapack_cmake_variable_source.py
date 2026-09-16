"""A source that reaches its target only through a CMake *variable* is never
rewritten to the converted ``.cpp`` the overlay deleted, so the configure names
a file that is gone.

Provenance — extracted from the LAPACK EDD cycle that reported
``INSTALL/dsecnd_INT_ETIME.f`` as BUILD_FAIL:

    build_lapack/edd_loop.log:
        baseline PASS                                   ← curr/ configured from
                                                          benchmarks/lapack
        STEM [WIP] INSTALL/dsecnd_INT_ETIME.f (1 cpp, 6793 f)
        overlay: 1/1 converted stem(s) as C++
        cmake cache rooted at benchmarks/lapack — discarding it for
          build_lapack/curr/src_overlay
        StemState.BUILD   log: build_lapack/f2c_log/INSTALL/dsecnd_INT_ETIME.log

    build_lapack/f2c_log/INSTALL/dsecnd_INT_ETIME.log:
        -- Looking for Fortran INT_ETIME - found
        -- --> Will use second_INT_ETIME.f and dsecnd_INT_ETIME.f as timing
              function.
        CMake Error at SRC/CMakeLists.txt:538 (add_library):
          Cannot find source file:
            build_lapack/curr/src_overlay/INSTALL/dsecnd_INT_ETIME.f
          No SOURCES given to target: lapack_obj

LAPACK names that file only through a variable.  ``benchmarks/lapack/
CMakeLists.txt`` builds the path from the compiler probe's answer

    set(SECOND_SRC  ${LAPACK_SOURCE_DIR}/INSTALL/second_${TIME_FUNC}.f)
    set(DSECOND_SRC ${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.f)

and ``SRC/CMakeLists.txt`` splices it into two source lists — ``${SECOND_SRC}``
into SCLAUX (line 64) and ``../INSTALL/dlamch.f ${DSECOND_SRC}`` into DZLAUX
(line 85).  With the bundled BLAS the probe answers ``INT_ETIME``, so both
expand to ``<source dir>/INSTALL/<name>_INT_ETIME.f``.

Root cause — the overlay's ``.f``→``.cpp`` rewrite
(``build_lapack._rewrite_fortran_sources``) is a **token** pass: it rewrites the
spellings of Fortran sources it can read in the CMake text.  ``${DSECOND_SRC}``
is one token and expands to nothing it recognises, so nothing is rewritten —
while ``_apply_cpp_replacement`` has already DELETED the overlay's
``dsecnd_INT_ETIME.f`` (that deletion is what makes the token pass necessary at
all).  The configure then asks CMake for a file the overlay no longer holds and
dies, and it dies for the whole project: ``No SOURCES given to target:
lapack_obj`` takes ``Configuring incomplete`` before a single object is built.

The stem is not at fault.  ``dsecnd_INT_ETIME.f`` is four statements calling the
``ETIME`` intrinsic, it converts cleanly, and its ``.cpp`` compiles — the
failure is entirely in how the build reaches it.  That is why this is a unit
case over the builder's own entry points rather than a ``.f`` case over the
converter: no Fortran text can make deepf2c produce this error.

Why the variable really is opaque to the token pass: the value's last component
is ``${TIME_FUNC}.f``, so the character before the extension is ``}``, not a
name.  Even resolving the variable statically would not hand the pass a
spelling — the answer is a compiler probe taken at configure time.  The rewrite
of the *value* must therefore be conditional: point the variable at ``.cpp``
when the conversion produced one, and leave it at ``.f`` when it did not (the
probe may equally answer ``NONE``, and ``dsecnd_NONE.f`` is never converted).
The corpus below carries both legs at once — a variable-mediated source that IS
converted (``${DSECOND_SRC}``) and a variable-mediated one that is NOT
(``${SECOND_SRC}``, the sibling still queued in the EDD loop) — so an
unconditional ``.f``→``.cpp`` rewrite of ``set()`` values fails here on the
unconverted leg, and the literal unconverted ``../INSTALL/dlamch.f`` beside them
fails it for the token pass.

Brother scan — ``${SECOND_SRC}`` and ``${DSECOND_SRC}`` are the only two
sources in the corpus named through a CMake variable, and they are the same
shape (both ``set()`` once in the top-level file, both spliced into a source
list in ``SRC/CMakeLists.txt``, both ``${LAPACK_SOURCE_DIR}``-anchored).  The
converted/unconverted pair below is the difference between them — LAPACK
converts one stem per cycle, so while ``dsecnd_INT_ETIME`` is the WIP stem its
sibling ``second_INT_ETIME`` is still Fortran.  No other live site exists: every
other Fortran source in LAPACK's CMake files is written as a literal token
(``../INSTALL/dlamch.f``, ``slartg.f90``, the 348 ``TESTING/EIG`` names), which
is the shape the existing token pass already handles.

Not a vacuous pass.  Step 0 pins the corpus's Fortran as correct and running.
Step 1 asserts the pure-Fortran baseline is green AND that its configure really
resolved the variable — the executable it built runs and self-checks, which can
only happen if ``${DSECOND_SRC}`` named the Fortran source.  Step 2 asserts the
mixed build is green, quotes no "Cannot find source file", compiled the
converted stem from its ``.cpp``, left the unconverted sibling and the literal
neighbour on Fortran, and that the executable built this way still runs and
self-checks — the evidence the symbol came out of the converted translation
unit rather than out of a Fortran file that quietly stayed behind.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

BUILDER = ROOT / '.github' / 'skills' / 'lapack-build' / 'scripts'
sys.path.insert(0, str(BUILDER))

import build_lapack  # noqa: E402

FFLAGS = '-O2 -fno-automatic'
CXXFLAGS = '-O2'

# The stem the EDD cycle was converting, and the sibling it had not reached
# yet.  The probe's answer is pinned rather than probed so the case does not
# also depend on a compiler's ETIME: what is under test is how the build
# reaches a source, not which timing function this machine has.
_TIME_FUNC = 'INT_ETIME'
_CONVERTED = f'INSTALL/dsecnd_{_TIME_FUNC}.f'
_UNCONVERTED = f'INSTALL/second_{_TIME_FUNC}.f'


def _make_corpus(tmp_path: Path) -> Path:
    """A miniature LAPACK-shaped corpus: the variable, and its two consumers.

    Faithful in the four respects that matter — the variable is ``set()`` in
    the top-level file and spliced into a source list in a subdirectory (so a
    fix that resolves the value against the *consumer's* directory instead of
    the defining scope does not silently pass), its value ends in a nested
    ``${...}`` expansion (so the token pass cannot read a name out of it), the
    defining file is nonetheless one the token pass DOES select — LAPACK's
    top-level ``CMakeLists.txt`` is selected for its literal ``BLAS/SRC/lsame.f``
    at line 700 while the ``set()`` sits at line 363, so the case is about the
    variable and not about file selection — and the same source list also names
    an unconverted source literally, the way LAPACK's ``DZLAUX`` carries
    ``../INSTALL/dlamch.f`` beside ``${DSECOND_SRC}``.
    """
    corpus = tmp_path / 'corpus'
    (corpus / 'SRC').mkdir(parents=True)
    (corpus / 'INSTALL').mkdir(parents=True)
    (corpus / 'BASESRC').mkdir(parents=True)

    (corpus / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\n'
        'project(LAPACK C Fortran)\n'
        f'set(TIME_FUNC {_TIME_FUNC})\n'
        'set(SECOND_SRC '
        '${LAPACK_SOURCE_DIR}/INSTALL/second_${TIME_FUNC}.f)\n'
        'set(DSECOND_SRC '
        '${LAPACK_SOURCE_DIR}/INSTALL/dsecnd_${TIME_FUNC}.f)\n'
        'add_subdirectory(SRC)\n'
        'add_subdirectory(INSTALL)\n'
        # LAPACK's top-level file is one the rewrite selects because of lines
        # like these (``BLAS/SRC/lsame.f``), even though its ``set()`` values
        # are what go stale.  Same shape here.
        'add_library(miniblas STATIC BASESRC/lsame.f)\n')
    (corpus / 'BASESRC' / 'lsame.f').write_text(
        '      LOGICAL FUNCTION LSAME(CA, CB)\n'
        '      CHARACTER CA, CB\n'
        '      LSAME = CA .EQ. CB\n'
        '      END\n')

    # LAPACK's SRC/CMakeLists.txt: a literal unconverted neighbour and two
    # variable-mediated sources in one list.
    (corpus / 'SRC' / 'CMakeLists.txt').write_text(
        'add_library(minilap STATIC foo.f ../INSTALL/dlamch.f '
        '${SECOND_SRC} ${DSECOND_SRC})\n')
    (corpus / 'SRC' / 'foo.f').write_text(
        '      SUBROUTINE FOO\n'
        '      END\n')

    (corpus / 'INSTALL' / 'CMakeLists.txt').write_text(
        'add_executable(secondtst secondtst.f)\n'
        'target_link_libraries(secondtst minilap)\n')
    (corpus / 'INSTALL' / f'dsecnd_{_TIME_FUNC}.f').write_text(
        '      DOUBLE PRECISION FUNCTION DSECND()\n'
        '      DSECND = 42.0D0\n'
        '      END\n')
    (corpus / 'INSTALL' / f'second_{_TIME_FUNC}.f').write_text(
        '      REAL FUNCTION SECOND()\n'
        '      SECOND = 0.0\n'
        '      END\n')
    (corpus / 'INSTALL' / 'dlamch.f').write_text(
        '      DOUBLE PRECISION FUNCTION DLAMCH(CMACH)\n'
        '      CHARACTER CMACH\n'
        '      DLAMCH = 1.0D0\n'
        '      END\n')
    (corpus / 'INSTALL' / 'secondtst.f').write_text(
        '      PROGRAM SECONDTST\n'
        '      DOUBLE PRECISION DSECND, DLAMCH\n'
        '      EXTERNAL DLAMCH\n'
        '      IF (DSECND() .EQ. 42.0D0 .AND. DLAMCH(1) .EQ. 1.0D0) THEN\n'
        "        PRINT *, 'SELF-CHECK OK'\n"
        '      ELSE\n'
        "        PRINT *, 'SELF-CHECK FAILED'\n"
        '      END IF\n'
        '      END\n')
    return corpus


def _make_candidates(tmp_path: Path) -> Path:
    """The conversion output — ONLY the dsecnd stem, as in the live cycle."""
    cand = tmp_path / 'cpp_candidates'
    (cand / 'INSTALL').mkdir(parents=True)
    (cand / 'INSTALL' / f'dsecnd_{_TIME_FUNC}.cpp').write_text(
        '// deepf2c output for INSTALL/dsecnd_INT_ETIME.f\n'
        'extern "C" {\n'
        'double dsecnd_() { return 42.0; }\n'
        '}\n')
    (cand / 'INSTALL' / f'dsecnd_{_TIME_FUNC}.h').write_text(
        '// header for INSTALL/dsecnd_INT_ETIME.f\n')
    return cand


def _run(exe: Path) -> subprocess.CompletedProcess:
    return subprocess.run([str(exe)], capture_output=True, text=True)


def test_mixed_build_after_a_baseline_whose_source_is_named_by_a_variable(
        tmp_path, monkeypatch):
    """The loop's baseline → first-WIP sequence, over a variable-named source.

    Not a vacuous pass: step 0 pins the corpus's Fortran as correct and
    running, step 1 is asserted green AND to have produced an executable that
    self-checks (the proof its configure resolved ``${DSECOND_SRC}``), and
    step 2 must be green with the stem compiled from its ``.cpp`` and the
    executable built this way still self-checking.
    """
    if shutil.which('cmake') is None or shutil.which('ninja') is None:
        pytest.skip('cmake and ninja are required to drive the builder')
    if shutil.which('gfortran') is None:
        pytest.skip('gfortran is required to pin the reference side')

    corpus = _make_corpus(tmp_path)
    candidates = _make_candidates(tmp_path)

    # 0. The reference side: the corpus's Fortran is correct and runs, with the
    #    variable's value spelled out by hand.
    exe = tmp_path / 'secondtst_ref'
    subprocess.run(['gfortran',
                    str(corpus / 'INSTALL' / f'dsecnd_{_TIME_FUNC}.f'),
                    str(corpus / 'INSTALL' / f'second_{_TIME_FUNC}.f'),
                    str(corpus / 'INSTALL' / 'dlamch.f'),
                    str(corpus / 'INSTALL' / 'secondtst.f'),
                    '-o', str(exe)], check=True, capture_output=True, text=True)
    run = _run(exe)
    assert run.returncode == 0, (
        f'the reference program must exit 0:\n{run.stderr}')
    assert 'SELF-CHECK OK' in run.stdout, (
        f'the reference program must print its self-check:\n{run.stdout}')

    monkeypatch.setattr(build_lapack, 'LAPACK_ROOT', corpus)

    build_dir = tmp_path / 'build'

    # 1. The baseline: pure Fortran, into the build dir the loop shares with
    #    every later stem.  Its configure expands ${DSECOND_SRC} from the source
    #    tree, which is what makes step 2 collide.
    ok, out = build_lapack._build_fort(build_dir, 4, FFLAGS, clean=True)
    assert ok, f'the pure-Fortran baseline itself must build:\n{out[-2000:]}'
    baseline_exe = build_dir / 'INSTALL' / 'secondtst'
    assert baseline_exe.is_file(), (
        'the baseline must have built the executable — otherwise this case is '
        f'not exercising the variable at all:\n{out[-2000:]}')
    run = _run(baseline_exe)
    assert run.returncode == 0 and 'SELF-CHECK OK' in run.stdout, (
        'the baseline\'s own configure must have resolved the variable to the '
        f'corpus\'s Fortran source:\n{run.stdout}\n{run.stderr}')

    # 2. The first stem is promoted to WIP → the mixed build, same directory,
    #    but now the source tree is the overlay, where the stem's .f is gone.
    build_lapack._setup_build_dir(build_dir, cpp_candidates_dir=candidates)
    state = {'stem_status': {_CONVERTED: 'WIP'}}
    ok, out = build_lapack._build_mixed(
        build_dir, state, 4, FFLAGS, CXXFLAGS, clean=False, incremental=False,
        cpp_candidates_dir=candidates)

    assert ok, (
        'the overlay replaced ' + _CONVERTED + ' with its .cpp, but the target '
        'reaches that source only through the DSECOND_SRC variable, whose value '
        'still names the .f the overlay deleted — so the whole configure dies '
        'on a file that is not there (the real build reported "Cannot find '
        'source file: .../INSTALL/dsecnd_INT_ETIME.f", then "No SOURCES given '
        'to target: lapack_obj"):\n' + out[-2000:])
    assert 'Cannot find source file' not in out, (
        f'a source the configure cannot satisfy reached CMake:\n{out[-2000:]}')
    assert build_lapack._stem_compiled_as_cpp(build_dir, _CONVERTED,
                                              candidates), (
        'the converted stem was not compiled from its .cpp in this build')
    # The other two are NOT converted: the variable's rewrite must be decided
    # per file, not applied to every .f it can see.  A sibling left Fortran, or
    # the literal neighbour, would otherwise be renamed to a .cpp that does not
    # exist — the same configure error on a source that never left Fortran.
    overlay = build_dir / 'src_overlay'
    for stem in (_UNCONVERTED, 'INSTALL/dlamch.f'):
        rel = Path(stem)
        assert (overlay / rel).is_file(), (
            f'{stem} is not converted, so the overlay must still hold its '
            f'Fortran source')
        assert not (overlay / rel.with_suffix('.cpp')).exists(), (
            f'{stem} was renamed to .cpp although nothing converted it')
    assert not list(build_dir.rglob(f'second_{_TIME_FUNC}.cpp.o')), (
        'the unconverted sibling was compiled as C++')
    assert not list(build_dir.rglob('dlamch.cpp.o')), (
        'the literal unconverted neighbour was compiled as C++')

    # The executable the mixed build produced really links the converted unit:
    # its self-check needs dsecnd_ (the .cpp) and dlamch_ (still Fortran).
    mixed_exe = build_dir / 'INSTALL' / 'secondtst'
    assert mixed_exe.is_file(), 'the mixed build must still produce the program'
    run = _run(mixed_exe)
    assert run.returncode == 0 and 'SELF-CHECK OK' in run.stdout, (
        f'the mixed build must produce a program that runs:\n{run.stdout}\n'
        f'{run.stderr}')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
