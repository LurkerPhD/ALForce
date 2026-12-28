"""External module supplied only as a prebuilt compiler .mod must resolve.

Provenance:
  - ``build_tblite/pipeline.log`` (2026-12-19): 7 files under
    ``benchmark/028-tblite/tblite/build/_deps/toml-f-src/test/unit/*.f90``
    (``build.f90``, ``lexer.f90``, ``main.f90``, ``parser.f90``, ``ser.f90``,
    ``sort.f90``, ``utils.f90``) fail with:
      ``error[E_UNSUP]: [R3] unresolved module 'testdrive'``
    followed by cascading ``E_UNBOUND`` errors for ``TYPE(ERROR_TYPE)``,
    ``TYPE(UNITTEST_TYPE)``, and ``TYPE(TESTSUITE_TYPE)``.
  - ``testdrive.mod`` is passed via
    ``--include-dir /home/lurker/.local/alforce-deps/include/test-drive/GNU-15.2.0``
    while its source is not in the conversion file list.
  - Because the ``E_UNSUP`` diagnostic carries an empty ``file`` field,
    ``triage_f2c_failures`` falls back to ``transpile-bisect`` on a subset
    containing ``build.f90`` alone, which additionally reports
    ``unresolved module 'tomlf_build'``, ``'tomlf'``, and ``'tomlf_constants'``.
    In the full 477-file ``generate.json``, those three modules resolve with
    zero errors; only ``testdrive`` is unresolved (28 diagnostics).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

EXT_MOD_SRC = """\
module prebuilt_ext_mod
  implicit none
  type :: helper_t
    integer :: x = 0
  end type helper_t
end module prebuilt_ext_mod
"""

CONSUMER_SRC = """\
module consumer_mod
  use prebuilt_ext_mod
  implicit none
contains
  subroutine use_it(h)
    type(helper_t), intent(inout) :: h
    h%x = 1
  end subroutine use_it
end module consumer_mod
"""


def test_prebuilt_external_mod_resolves_use(tmp_path: Path) -> None:
    """USE of an external module available as .mod in include/mod dirs must resolve."""
    gfortran = shutil.which("gfortran")
    if gfortran is None:
        pytest.skip("gfortran is required to generate the prebuilt .mod fixture")

    inc_dir = tmp_path / "inc"
    inc_dir.mkdir(parents=True, exist_ok=True)
    ext_src = tmp_path / "prebuilt_ext_mod.f90"
    ext_src.write_text(EXT_MOD_SRC, encoding="utf-8")
    subprocess.run(
        [gfortran, "-fsyntax-only", f"-J{inc_dir}", str(ext_src)],
        check=True,
    )
    ext_src.unlink()
    assert (inc_dir / "prebuilt_ext_mod.mod").is_file()

    consumer = tmp_path / "consumer.f90"
    consumer.write_text(CONSUMER_SRC, encoding="utf-8")
    parsed = parse_source_file(consumer, include_dirs=[str(inc_dir)])
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    ctx.mod_dirs = (str(inc_dir),)

    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    unresolved = [
        d for d in res.diagnostics.errors()
        if "unresolved module 'prebuilt_ext_mod'" in (d.message or "")
    ]
    assert not unresolved, [str(d) for d in unresolved]
    emitted_names = sorted(Path(p).name for p in ctx._emitted)
    assert emitted_names == ["consumer.f90"], (
        f"expected consumer.f90 to emit, got {emitted_names}; "
        f"errors={[str(d) for d in list(res.diagnostics.errors())[:5]]}"
    )
