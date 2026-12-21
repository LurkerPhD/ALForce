"""REAL(kind=10) and COMPLEX(kind=10) rejected by declaration solver.

Provenance:
  - benchmark/028-tblite/tblite/build/_deps/toml-f-src/test/unit/build.f90
    (and the 6 sibling toml-f unit tests that ``use testdrive``)
  - /home/lurker/.local/alforce-deps/include/test-drive/GNU-15.2.0/testdrive.mod
    (synthesized by ``gfortran_mod_to_fortran_stub`` into a stub containing
    ``real(kind=10)`` and ``complex(kind=10)`` in ``check_complex_absrel_xdp``
    and related gfortran 80-bit extended-precision overloads)

Root cause:
  In ``src/alforce/passes/_solve_decls.py:1500``, the kind selector solver
  rejects ``kind=10`` (gfortran x86_64 extended precision ``xdp``) with::

      error[E_UNSUP]: [R2] unsupported kind selector value 10 for REAL
      error[E_UNSUP]: [R2] unsupported kind selector value 10 for COMPLEX

  This cascades into ``E_STORAGE_LAYOUT`` errors on the synthesized
  ``testdrive`` stub entities and aborts transpilation of all 7
  ``toml-f-src/test/unit/*.f90`` files.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_real_complex_kind10_transpiles(tmp_path: Path) -> None:
    src = tmp_path / "gap_real_complex_kind10.f90"
    src.write_text(
        "module gap_real_complex_kind10\n"
        "   implicit none\n"
        "contains\n"
        "   subroutine check_xdp(actual, expected, thr_abs)\n"
        "      complex(kind=10), intent(in) :: actual\n"
        "      complex(kind=10), intent(in) :: expected\n"
        "      real(kind=10), intent(in) :: thr_abs\n"
        "   end subroutine check_xdp\n"
        "end module gap_real_complex_kind10\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts_v2" / "run_pipeline.py"),
            "--to-step",
            "transpile",
            "--fc",
            "gfortran",
            "--output-dir",
            str(out_dir),
            "--force",
            str(src),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    gen_json = out_dir / ".f2c_work" / "generate.json"
    assert gen_json.is_file(), f"missing generate.json; stdout={proc.stdout}\nstderr={proc.stderr}"
    data = json.loads(gen_json.read_text(encoding="utf-8"))
    errors = [
        d for d in data.get("diagnostics", []) if d.get("severity") == "error"
    ]
    kind10_errors = [
        d for d in errors if "unsupported kind selector value 10" in d.get("message", "")
    ]
    assert not kind10_errors, kind10_errors
    assert not errors, errors
    assert (out_dir / "gap_real_complex_kind10.cpp").is_file()
