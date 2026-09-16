"""A converted source must be compilable from EVERY place the overlay builds.

LAPACK's `INSTALL/` subdirectory is its own CMake project — ``project(TIMING
Fortran)`` — and CMake's ``try_compile`` runs a NESTED configure of that
subdirectory ALONE.  `include_directories()` set in the enclosing scope is not
inherited there (a nested ``project()`` seals its own scope, like
``enable_language``), so a converted source reached through INSTALL's own
``CMakeLists.txt`` was compiled with the deepf2c include path missing:

    CMakeConfigureLog.yaml:
      Run Build Command(s): ninja -v secondtst_INT_ETIME
      [1/5] /usr/bin/c++ -o CMakeFiles/secondtst_INT_ETIME.dir/\
            second_INT_ETIME.cpp.o -c .../INSTALL/second_INT_ETIME.cpp
      .../INSTALL/second_INT_ETIME.cpp:7:10: fatal error:
        runtime/common.h: No such file or directory

LAPACK's ``CheckTimeFunction`` uses exactly that probe to pick its timing
function (``CHECK_TIME_FUNCTION(INT_ETIME TIME_FUNC)``), so the failure made
it report "not found" and fall through to the NEXT candidate:

    origin (pure Fortran)   TIME_FUNC=INT_ETIME
    overlay (mixed)         TIME_FUNC=INT_CPU_TIME

The overlay therefore changed WHICH SOURCES LAPACK COMPILES — a configuration
drift, not just a missing object.  It also cost the conversion its objects:
INSTALL's targets are outside the default ``all`` target (the corpus only
builds them inside the probe), and ``testieee``/``testversion`` name
``ilaver.cpp``, so ``_stem_compiled_as_cpp`` answered False for four stems
whose conversion was fine, and ``find_bad_apples`` aborted:

    batch judged clean but 4 stem(s) have no .cpp build artifact
    (overlay/apply failure): INSTALL/dsecnd_INT_ETIME.f, ...

The fix is per-file rather than per-tree: the runtime include path and the
deepf2c defines are appended to every ``CMakeLists.txt`` that names a
converted source, so a file that is built on its own still finds them.  This
case drives a real ``cmake`` over a two-file tree — one that names the
converted source — and asserts the conversion compiles.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _builder():
    spec = importlib.util.spec_from_file_location(
        'lapack_builder_under_test',
        ROOT / '.github/skills/lapack-build/scripts/build_lapack.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules['lapack_builder_under_test'] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope='module')
def bl():
    return _builder()


def _overlay(tmp_path: Path) -> Path:
    """A minimal overlay: a root project() + a subdirectory that is its own.

    The shape that matters is the one LAPACK has — the subdirectory declares
    ``project()`` and a target naming a converted ``.cpp``, which is what
    makes its compilation a separate configure with its own include path.
    """
    overlay = tmp_path / 'src_overlay'
    (overlay / 'SUB').mkdir(parents=True)
    (overlay / 'CMakeLists.txt').write_text(textwrap.dedent("""\
        cmake_minimum_required(VERSION 3.18)
        project(TOP C)
        add_subdirectory(SUB)
        """))
    (overlay / 'SUB' / 'CMakeLists.txt').write_text(textwrap.dedent("""\
        cmake_minimum_required(VERSION 3.18)
        project(SUB CXX)
        add_library(subobj OBJECT converted.f)
        """))
    # The applied conversion: the overlay's `.f` is GONE (the apply deletes
    # it) and the `.cpp` sits in its place, while the CMake file still names
    # the `.f` — which is exactly the state `rewrite_fortran_sources` reads.
    # The generated source includes the runtime by its corpus-relative path,
    # exactly as deepf2c writes it.
    (overlay / 'SUB' / 'converted.cpp').write_text(
        '#include <cstdint>\n'
        '#include "runtime/common.h"\n'
        'int converted() { return (int)sizeof(f2c_i4); }\n')
    return overlay


def _configure(overlay: Path, bl) -> tuple[int, str]:
    """Build the converted object the way LAPACK's probe reaches it.

    ``CheckTimeFunction`` calls the second form of ``try_compile`` — ``(RES
    <bindir> <srcdir> <project> <target>)`` — which configures ``<srcdir>``
    as its OWN top-level project.  That is the whole point: a nested
    ``project()`` does not inherit the enclosing file's
    ``include_directories``, so configuring ``SUB`` directly is what
    reproduces the probe rather than flattering it through
    ``add_subdirectory`` (which DOES inherit, and hid this bug in an earlier
    draft of this test).
    """
    build = overlay.parent / 'subbuild'
    cfg = subprocess.run(
        ['cmake', '-S', str(overlay / 'SUB'), '-B', str(build), '-G', 'Ninja'],
        capture_output=True, text=True, timeout=300)
    if cfg.returncode != 0:
        return cfg.returncode, cfg.stdout + cfg.stderr
    bld = subprocess.run(['cmake', '--build', str(build)],
                         capture_output=True, text=True, timeout=300)
    return bld.returncode, bld.stdout + bld.stderr


@pytest.mark.skipif(shutil.which('cmake') is None,
                    reason='cmake is required to drive the overlay tree')
def test_a_converted_source_builds_from_its_own_cmake_subdirectory(
        bl, tmp_path, monkeypatch):
    """The converted source must find the runtime headers where it is built.

    Red before the fix: the include path lives only in the ROOT file's
    managed block, so the subdirectory's own configure cannot see it and the
    compile dies on ``runtime/common.h``.  That is the failure that made
    LAPACK's timing-function probe answer "not found".
    """
    overlay = _overlay(tmp_path)
    monkeypatch.setattr(bl, 'LAPACK_ROOT', tmp_path / 'corpus')
    monkeypatch.setattr(bl, 'RUNTIME_DIR', ROOT / 'src')
    bl._enable_cxx_in_cmake(overlay)

    rc, out = _configure(overlay, bl)
    assert rc == 0, (
        'a converted source must compile from the subdirectory that builds '
        'it — its configure does not inherit the root include_directories, '
        'so the runtime path has to be stated in the file that names it:\n'
        + out[-3000:])


@pytest.mark.skipif(shutil.which('cmake') is None,
                    reason='cmake is required to drive the overlay tree')
def test_the_path_is_added_even_when_the_rewrite_had_nothing_to_do(
        bl, tmp_path, monkeypatch):
    """A second pass over an already-rewritten overlay must still add it.

    ``rewrite_fortran_sources`` is idempotent, so on the second build it
    reports zero respellings for a file that already names its ``.cpp`` —
    which is every file, since the overlay persists (``_ensure_overlay``
    copies the corpus only when the overlay is absent).  Gating the include
    block on that count left every subdirectory without the path from the
    SECOND build onward, so this asks the file what it names instead.
    """
    overlay = _overlay(tmp_path)
    monkeypatch.setattr(bl, 'LAPACK_ROOT', tmp_path / 'corpus')
    monkeypatch.setattr(bl, 'RUNTIME_DIR', ROOT / 'src')

    bl._enable_cxx_in_cmake(overlay)
    first = (overlay / 'SUB' / 'CMakeLists.txt').read_text()
    assert 'runtime' in first, 'the first pass must add the path'
    assert 'converted.cpp' in first, 'the first pass must respell the source'

    # Drop the block to model the re-run's starting state, leaving the file
    # already respelled — exactly what a persistent overlay looks like.
    stripped = '\n'.join(
        ln for ln in first.splitlines()
        if 'deepf2c runtime include' not in ln
        and not ln.strip().startswith('include_directories('))
    (overlay / 'SUB' / 'CMakeLists.txt').write_text(stripped + '\n')
    assert 'converted.cpp' in stripped and 'runtime' not in stripped

    bl._enable_cxx_in_cmake(overlay)
    assert 'runtime' in (overlay / 'SUB' / 'CMakeLists.txt').read_text(), (
        'the path was not re-added: the rewrite reports 0 changes for a file '
        'that already says .cpp, so "did anything change" cannot decide it')


@pytest.mark.skipif(shutil.which('cmake') is None,
                    reason='cmake is required to drive the overlay tree')
def test_the_path_is_dropped_when_the_file_stops_naming_a_conversion(
        bl, tmp_path, monkeypatch):
    """A stem leaving the converted set must take the block with it.

    The rewrite is bidirectional — it turns a ``.cpp`` token back into ``.f``
    when the stem leaves the converted set — so a file can stop naming a
    conversion.  A block that only ever grew would linger there and leave the
    overlay disagreeing with the state table, which is the drift
    ``_restore_overlay_stem`` exists to prevent.
    """
    overlay = _overlay(tmp_path)
    monkeypatch.setattr(bl, 'LAPACK_ROOT', tmp_path / 'corpus')
    monkeypatch.setattr(bl, 'RUNTIME_DIR', ROOT / 'src')
    bl._enable_cxx_in_cmake(overlay)
    sub = overlay / 'SUB' / 'CMakeLists.txt'
    assert 'runtime' in sub.read_text()

    # The conversion leaves the set: the .cpp is gone and the file says .f.
    (overlay / 'SUB' / 'converted.cpp').unlink()
    (overlay / 'SUB' / 'converted.f').write_text('      SUBROUTINE CONVERTED\n')
    sub.write_text(sub.read_text().replace('converted.cpp', 'converted.f'))

    bl._enable_cxx_in_cmake(overlay)
    text = sub.read_text()
    assert 'runtime' not in text, (
        'the file stopped naming a conversion, so the runtime path it was '
        'given must be removed:\n' + text)


@pytest.mark.skipif(shutil.which('cmake') is None,
                    reason='cmake is required to drive the overlay tree')
def test_only_the_file_naming_the_conversion_is_given_the_path(
        bl, tmp_path, monkeypatch):
    """A CMake file with no converted source is left alone.

    The injection is per-file on purpose: every LAPACK subdirectory is its own
    project(), so a root-only or blanket rewrite either misses the probe's
    configure or rewrites files that have nothing to convert.
    """
    overlay = _overlay(tmp_path)
    plain = overlay / 'PLAIN'
    plain.mkdir()
    (plain / 'CMakeLists.txt').write_text(textwrap.dedent("""\
        cmake_minimum_required(VERSION 3.18)
        project(PLAIN Fortran)
        add_library(plainobj OBJECT plain.f)
        """))
    (plain / 'plain.f').write_text('      SUBROUTINE PLAIN\n      END\n')

    monkeypatch.setattr(bl, 'LAPACK_ROOT', tmp_path / 'corpus')
    monkeypatch.setattr(bl, 'RUNTIME_DIR', ROOT / 'src')
    bl._enable_cxx_in_cmake(overlay)

    text = (plain / 'CMakeLists.txt').read_text()
    assert 'runtime' not in text and 'f2c_i4' not in text, (
        'a subdirectory with no converted source must not be rewritten:\n'
        + text)


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
