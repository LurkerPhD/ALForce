"""The extended-API generator must find a converted ``_64`` twin where the
conversion actually put it — under its CMake file's own path in the tree.

Source: benchmarks/lapack/INSTALL/dsecnd_INT_ETIME.f, the LAPACK EDD loop's
first stem.  With the ETIME emission fixed it compiles and the mixed build
reaches the link, where it dies on:

    dchkrfp_64.f:(.text+0x1b): undefined reference to `dsecnd_64_'
    dchkab_64.f:(.text+0x1b): undefined reference to `dsecnd_64_'
    dchkaa_64.F:(.text+0xd4): undefined reference to `dsecnd_64_'

LAPACK's ``_64`` extended API is not source in the corpus — CMake derives it.
``generate_64bit_suffixed_sources`` copies each base source and suffixes the
name, and it refuses an input whose extension is not Fortran.  Once the overlay
holds the base as ``.cpp`` there is no Fortran input left, so the target's
``sources_64`` comes back empty and the loop's own overlay helper
(``_adopt_converted_64_sources``) is supposed to adopt the converted twin
instead.

It looked in the wrong two places.  The conversion roots its output at the
BUILD tree, so a directory CMake generates into ``<build>/SRC/<target>_64_sources``
is mirrored at ``cpp_candidates/SRC/<target>_64_sources`` — the twin carries
the same path below ``cpp_candidates`` that its CMake file carries below the
source root.  The helper looked for ``cpp_candidates/<target>_64_sources``
directly beside the CMake file and two levels up, and ``SRC/lapack_64_sources``
matched neither:

    MISSING  <overlay>/SRC/cpp_candidates/lapack_64_sources/dsecnd_INT_ETIME_64.cpp
    MISSING  <overlay>/cpp_candidates/lapack_64_sources/dsecnd_INT_ETIME_64.cpp
    EXISTS   <overlay>/cpp_candidates/SRC/lapack_64_sources/dsecnd_INT_ETIME_64.cpp

A miss is silent: the ``.cpp`` input is neither adopted nor derived, so the
source simply vanishes from the target and the failure surfaces far away as an
undefined symbol.

This case drives the real helper over a miniature LAPACK-shaped tree and then
configures it with CMake — the point is not the text of the generated override
but whether the configure brings the twin into the target.  A link that needs
the ``_64`` symbol is the assertion, since that is what the corpus failed on.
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


def _run(cmd, **kw):
    kw.setdefault('capture_output', True)
    kw.setdefault('text', True)
    kw.setdefault('timeout', 300)
    return subprocess.run(cmd, **kw)


def _make_corpus(tmp_path: Path) -> Path:
    """A miniature LAPACK-shaped tree: a base source, its ``_64`` consumer.

    Faithful where it matters: the generator lives in ``CMAKE/`` as a real
    function the overlay renames and overrides, the base source is named in a
    SUBDIRECTORY (so its ``_64_sources`` dir is reached by a relative path, not
    a bare one), and a target links a symbol that only the ``_64`` twin
    provides — so a twin that is not found is a link error, not a silent skip.
    """
    corpus = tmp_path / 'corpus'
    (corpus / 'CMAKE').mkdir(parents=True)
    (corpus / 'SRC').mkdir(parents=True)

    (corpus / 'CMakeLists.txt').write_text(
        'cmake_minimum_required(VERSION 3.18)\n'
        'project(Mini C Fortran)\n'
        'list(APPEND CMAKE_MODULE_PATH "${CMAKE_CURRENT_SOURCE_DIR}/CMAKE")\n'
        'include(ExtendedAPIHelpers)\n'
        'add_subdirectory(SRC)\n')

    # The real generator's shape: copy the input and suffix its name, refusing
    # anything that is not Fortran.  Kept minimal but with the same contract,
    # because the override delegates to this under another name.
    (corpus / 'CMAKE' / 'ExtendedAPIHelpers.cmake').write_text(
        'function(generate_suffixed_sources target source_list '
        'generated_sources)\n'
        '  set(options NO_STRING_REPLACEMENTS)\n'
        '  set(oneValueArgs SUFFIX)\n'
        '  cmake_parse_arguments(PARSE_ARGV 3 ext "${options}" '
        '"${oneValueArgs}" "")\n'
        '  set(_dest "${CMAKE_CURRENT_BINARY_DIR}/${target}'
        '${ext_SUFFIX}_sources")\n'
        '  file(MAKE_DIRECTORY "${_dest}")\n'
        '  set(_outs)\n'
        '  foreach(_s IN LISTS ${source_list})\n'
        '    get_filename_component(_n "${_s}" NAME_WLE)\n'
        '    get_filename_component(_e "${_s}" EXT)\n'
        '    if(NOT _e STREQUAL ".f" AND NOT _e STREQUAL ".f90")\n'
        '      continue()\n'
        '    endif()\n'
        '    get_filename_component(_a "${_s}" ABSOLUTE BASE_DIR '
        '"${CMAKE_CURRENT_SOURCE_DIR}")\n'
        '    set(_o "${_dest}/${_n}${ext_SUFFIX}${_e}")\n'
        '    configure_file("${_a}" "${_o}" COPYONLY)\n'
        '    list(APPEND _outs "${_o}")\n'
        '  endforeach()\n'
        '  set(${generated_sources} "${_outs}" PARENT_SCOPE)\n'
        'endfunction()\n'
        '\n'
        'function(generate_64bit_suffixed_sources target source_list '
        'generated_sources)\n'
        '  generate_suffixed_sources("${target}" "${source_list}" _g '
        'SUFFIX "_64")\n'
        '  set(${generated_sources} "${_g}" PARENT_SCOPE)\n'
        'endfunction()\n')

    # The base source, and a consumer that needs the _64 symbol.
    (corpus / 'SRC' / 'base.f').write_text(
        '      SUBROUTINE BASE\n'
        '      END\n')
    (corpus / 'SRC' / 'main.f').write_text(
        '      PROGRAM MAIN\n'
        '      CALL BASE64()\n'
        '      END\n')
    # The generator is invoked for the SAME target the base belongs to, which
    # is what puts the _64 sources into the library the program links.  The
    # source list is a VARIABLE, as in LAPACK (`generate_64bit_suffixed_sources
    # (${LAPACKLIB} SOURCES SOURCES_64)`), so the overlay's token rewrite
    # reaches it and the generator receives `.cpp` — a quoted literal would
    # keep its `.f` spelling and take the derive-from-Fortran path instead.
    (corpus / 'SRC' / 'CMakeLists.txt').write_text(
        'set(BASESRC base.f)\n'
        'add_library(minilap STATIC ${BASESRC})\n'
        'generate_64bit_suffixed_sources(minilap BASESRC S64)\n'
        'target_sources(minilap PRIVATE ${S64})\n'
        'add_executable(miniexe main.f)\n'
        'target_link_libraries(miniexe minilap)\n')
    return corpus


def _make_candidates(tmp_path: Path) -> Path:
    """The conversion output, laid out the way the pipeline lays it out.

    The base is converted, so its ``.f`` is gone from the overlay and the
    generator has no Fortran input for it.  Its converted ``_64`` twin sits
    under the SUBDIRECTORY's path below ``cpp_candidates`` — the layout the
    helper has to know about.
    """
    cand = tmp_path / 'cpp_candidates'
    (cand / 'SRC').mkdir(parents=True)
    (cand / 'SRC' / 'base.cpp').write_text(
        '// deepf2c output for SRC/base.f\n'
        'extern "C" {\n'
        'void base_() {}\n'
        '}\n')
    (cand / 'SRC' / 'minilap_64_sources').mkdir(parents=True)
    (cand / 'SRC' / 'minilap_64_sources' / 'base_64.cpp').write_text(
        '// deepf2c output for SRC/base.f (_64 extended API)\n'
        'extern "C" {\n'
        'void base64_() {}\n'
        '}\n')
    return cand


def test_a_converted_64_twin_is_adopted_from_its_own_subdirectory(
        tmp_path, monkeypatch):
    """The mixed build must link a symbol only the converted ``_64`` twin has."""
    if shutil.which('cmake') is None or shutil.which('ninja') is None:
        pytest.skip('cmake and ninja are required to drive the builder')
    if shutil.which('gfortran') is None or shutil.which('g++') is None:
        pytest.skip('gfortran and g++ are required to pin the reference side')

    corpus = _make_corpus(tmp_path)
    candidates = _make_candidates(tmp_path)
    monkeypatch.setattr(build_lapack, 'LAPACK_ROOT', corpus)

    build_dir = tmp_path / 'build'
    build_dir.mkdir()
    # The overlay: the corpus copied in, its converted sources swapped in, and
    # the loop's own overlay_* helpers applied — the real path, not a stub.
    overlay = build_dir / 'src_overlay'
    shutil.copytree(corpus, overlay)
    (overlay / 'SRC' / 'base.f').unlink()
    build_lapack._link_cpp_candidates(overlay, candidates)
    shutil.copy2(candidates / 'SRC' / 'base.cpp', overlay / 'SRC' / 'base.cpp')
    build_lapack._enable_cxx_in_cmake(overlay)

    cfg = _run(['cmake', '-S', str(overlay), '-B', str(build_dir / 'b'),
                '-G', 'Ninja', '-DCMAKE_Fortran_COMPILER=gfortran',
                '-DCMAKE_CXX_COMPILER=g++'])
    assert cfg.returncode == 0, (
        f'the overlay did not configure:\n{cfg.stdout[-2000:]}\n{cfg.stderr[-2000:]}')

    bld = _run(['cmake', '--build', str(build_dir / 'b')])
    assert bld.returncode == 0, (
        'the mixed build did not link.  The base source is converted, so the '
        'extended-API generator has no Fortran input to derive `base_64.f` '
        'from; its converted twin lives at '
        'cpp_candidates/SRC/minilap_64_sources/base_64.cpp, and the overlay '
        'helper must adopt it from there — a miss drops the source silently '
        'and surfaces as an undefined reference:\n'
        f'{bld.stdout[-2000:]}\n{bld.stderr[-2000:]}')
    assert 'undefined reference' not in (bld.stdout + bld.stderr), (
        f'the _64 symbol was not linked in:\n{bld.stderr[-1500:]}')


if __name__ == '__main__':
    raise SystemExit(pytest.main([__file__, '-q']))
