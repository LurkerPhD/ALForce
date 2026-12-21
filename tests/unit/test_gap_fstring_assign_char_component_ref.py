"""Fixed-length ``f2c::fstring<N>`` assigned from ``f2c::fortran_char`` /
``f2c::char_component_ref`` reads past declared length via ``strlen``.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/param/mask.f90
    (``record_from_table``: ``record%sym = table%key`` where ``record%sym`` is
    ``character(len=symbol_length)`` -> ``f2c::fstring<4>`` and ``table%key``
    is ``character(len=:), allocatable`` -> ``f2c::char_component_ref``)
  - build_tblite/bisect_logs/142.log (misattributed to ``scalapack``; actual
    failing suite is ``tblite/xtb-param`` ``mask-a``, non-deterministically
    SEGFAULTing in ``tblite_param_element::count_mask`` at ``element.f90:748``)

Root cause:
  ``f2c::fstring<N>`` defines ``operator=`` for ``char``, ``fstring_view``,
  ``fstring_dyn``, ``const char*``, ``std::string``, ``fstring<M>`` and
  ``common_ref<fstring<M>>``, but has NO ``operator=(const fortran_char&)``.
  When ``mask.cpp:422`` executes:
      ``record.sym = f2c::char_component_ref(table.toml_value.key, ...)``
  C++ converts ``char_component_ref`` (subclass of ``fortran_char``) via the
  implicit ``operator const char*()`` and calls ``fstring<4>::operator=(const
  char*)``, which runs ``std::strlen`` over the non-NUL-terminated descriptor
  buffer. Trailing heap garbage (observed in gdb: ``b'H\\xaf7\\xae'`` for a
  length-1 key ``"H"``) is copied into ``record.sym``. ``mask1%dump`` then
  writes that corrupted key to the TOML table, ``mask2%load`` fails lookup
  (``ir == 0``), leaves ``record(ii)`` default-initialized with unallocated
  ``levels``, and Fortran ``tblite_param_element::count_mask`` segfaults in
  ``memcpy`` on the array constructor ``[mask%zeff, ..., mask%levels, ...]``.

The test compiles and runs a small C++ driver against ``runtime/common.h``
using a non-NUL-terminated buffer with declared length 1 and asserts that
assigning it to ``f2c::fstring<4>`` yields ``"H   "``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_DRIVER = r"""
#include <cassert>
#include <cstring>
#include <iostream>
#include "runtime/common.h"

int main() {
    char raw_buf[4] = {'H', 'X', 'Y', 'Z'};

    f2c::char_component_storage storage{};
#ifdef F2C_ABI_IFORT
    storage.base_addr = raw_buf;
    storage.elem_len = 1;
    storage.flags = 0x81;
#else
    storage.data = raw_buf;
#endif
    size_t key_len = 1;

    f2c::fstring<4> sym;
    sym = f2c::char_component_ref(storage, key_len);

    if (std::memcmp(sym.data(), "H   ", 4) != 0) {
        std::cerr << "FAIL: char_component_ref assign copied past len=1: ["
                  << sym.data()[0] << sym.data()[1]
                  << sym.data()[2] << sym.data()[3] << "]\n";
        return 1;
    }

    f2c::char_component_ref ref(storage, key_len);
    const f2c::fortran_char& fc = ref;
    f2c::fstring<4> sym2;
    sym2 = fc;
    if (std::memcmp(sym2.data(), "H   ", 4) != 0) {
        std::cerr << "FAIL: fortran_char assign copied past len=1: ["
                  << sym2.data()[0] << sym2.data()[1]
                  << sym2.data()[2] << sym2.data()[3] << "]\n";
        return 2;
    }

    std::cout << "PASS\n";
    return 0;
}
"""


def test_fstring_assign_from_char_component_ref_respects_len(
    tmp_path: Path,
) -> None:
    src = tmp_path / "gap_fstring_assign_char_component_ref.cpp"
    exe = tmp_path / "gap_fstring_assign_char_component_ref"
    src.write_text(_DRIVER)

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

    run_res = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run_res.returncode == 0, run_res.stderr + run_res.stdout
