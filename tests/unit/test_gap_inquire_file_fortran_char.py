"""``f2c::inquire_file`` called with ``f2c::fortran_char`` reads past ``len()``
via implicit ``operator const char*()`` and ``strlen``.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/common/filesystem.F90
    (``findFile``: ``outName = joinPaths(char(searchPath(iPath)), trim(inName))``
    followed by ``inquire(file=outName, exist=exists)``, where ``outName`` is
    ``character(len=:), allocatable, intent(out)`` -> ``f2c::fortran_char&``)
  - build_dftbplus/bisect_logs/083.log (only rebuilt ``filesystem.cpp.o``;
    7 DFTB+ tests failed with ``SK file ... not found`` despite the file
    existing under ``DFTBPLUS_PARAM_DIR``)

Root cause:
  ``f2c::inquire_file`` (``src/alforce/runtime/io.h``) provides overloads for
  ``const char*``, ``const std::string&``, ``const fstring_view&``, and
  ``const fstring<N>&``, but has NO overload for ``const fortran_char&``.
  ``f2c::fortran_char`` provides only implicit ``operator const char*()``, not
  ``operator fstring_view()``.  When ``filesystem.cpp:146`` runs:
      ``f2c::inquire_file(outname).exist(exists);``
  overload resolution falls through to ``inquire_file(const char*)``, losing
  ``outname.len()`` and scanning past the non-NUL-terminated heap buffer.
  Observed in gdb/strace on ``timeprop/C60_triplet``:
      ``joinpaths`` returned the 91-byte path ending in ``C-C.skf``, while
      ``inquire_file_builder::exec`` called ``openat`` on
      ``.../C-C.skf01  -0.258045q`` -> ``ENOENT`` -> ``exists = .FALSE.``.

The test creates a real file in ``tmp_path``, wraps its path followed by
non-NUL trailing characters inside a ``f2c::char_component_ref`` with
declared length equal to the real path length, passes it as both
``const f2c::fortran_char&`` and ``f2c::char_component_ref`` to
``f2c::inquire_file(...).exist(...)``, and asserts ``exist`` is true.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_DRIVER = r"""
#include <iostream>
#include <string>
#include "runtime/common.h"

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: driver <existing-file-path>\n";
        return 3;
    }
    const std::string target = argv[1];
    std::string backed = target + "GARBAGE";
    size_t path_len = target.size();

    f2c::char_component_storage storage{};
#ifdef F2C_ABI_IFORT
    storage.base_addr = backed.data();
    storage.elem_len = path_len;
    storage.flags = 0x81;
#else
    storage.data = backed.data();
#endif

    f2c::char_component_ref ref(storage, path_len);
    const f2c::fortran_char& fc = ref;

    f2c_l4 exists_fc = 0;
    f2c::inquire_file(fc).exist(exists_fc);
    if (!exists_fc) {
        std::cerr << "FAIL: inquire_file(const fortran_char&) read past len="
                  << path_len << " (backed=" << backed << ")\n";
        return 1;
    }

    f2c_l4 exists_ref = 0;
    f2c::inquire_file(ref).exist(exists_ref);
    if (!exists_ref) {
        std::cerr << "FAIL: inquire_file(char_component_ref) read past len="
                  << path_len << " (backed=" << backed << ")\n";
        return 2;
    }

    std::cout << "PASS\n";
    return 0;
}
"""


def test_inquire_file_fortran_char_respects_len(tmp_path: Path) -> None:
    target = tmp_path / "existing.txt"
    target.write_text("ok\n", encoding="utf-8")

    src = tmp_path / "gap_inquire_file_fortran_char.cpp"
    exe = tmp_path / "gap_inquire_file_fortran_char"
    src.write_text(_DRIVER, encoding="utf-8")

    compile_res = subprocess.run(
        [
            "g++", "-std=c++17",
            "-DF2C_ABI_GFORTRAN", "-DF2C_COMPILER_GFORTRAN", "-DF2C_FC_GFORTRAN",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(src), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert compile_res.returncode == 0, compile_res.stderr

    run_res = subprocess.run([str(exe), str(target)], capture_output=True, text=True)
    assert run_res.returncode == 0, run_res.stderr + run_res.stdout
