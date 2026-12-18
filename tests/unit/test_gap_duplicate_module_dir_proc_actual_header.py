"""Two sources define the same MODULE name in distinct module directories
(``gfortran -J a_mod`` / ``-J b_mod``, as CMake does per target), and a
consumer whose own ``-J`` is ``a_mod`` passes one of the module's procedures as
a procedure actual.

Production case (027-dftd4, mixed build, BUILD_FAIL):
  - ``dftd4/build/_deps/multicharge-src/test/unit/test_model.f90`` declares
    ``module test_model`` in ``-J .../multicharge-build/test/unit``;
  - ``dftd4/test/unit/test_model.f90`` declares a different ``module
    test_model`` in ``-J .../build/test/unit``;
  - ``multicharge-src/test/unit/main.f90`` compiles with the multicharge
    module dir and calls ``new_testsuite("model", collect_model)`` (procedure
    actual).
  The generated ``main.cpp`` included BOTH
  ``.../multicharge-src/test/unit/test_model.h`` and
  ``test/unit/test_model.h``; the latter's ``poly_bindings<::d4_model>`` table
  references ``__dftd4_model_d4_MOD_get_atomic_c6`` and friends, which the
  multicharge tester does not link:
    undefined reference to `__dftd4_model_d4_MOD_get_atomic_c6`

Observed failure in this minimal case:
  Generated ``driver.cpp`` includes ``b/mod.h`` in addition to the resolved
  module A's ``a/mod.h``, so the driver object pulls in B's
  ``poly_bindings<b_shape>`` table and the link fails with
    undefined reference to `__dupmod_MOD_b_run`
  even though the Fortran compiler resolves ``use dupmod`` (with the driver's
  ``-J`` pointing at ``a_mod``) to module A only.

Root-cause note: ``association_closure`` filters duplicate module providers by
the consumer's per-file ``module_dir``, but ``name_export_plan``'s
``proc_file_by_abi_name`` maps a procedure-actual name to a single FileID
(last writer) without that filter, so the header dependency lands on the
foreign directory's module.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


_MOD_A = """\
module dupmod
  implicit none
  type :: a_shape
  contains
    procedure :: run => a_run
  end type a_shape
contains
  subroutine hello()
    print *, 'A'
  end subroutine hello
  subroutine a_run(self)
    class(a_shape), intent(in) :: self
    print *, 'A_RUN'
  end subroutine a_run
end module dupmod
"""

_MOD_B = """\
module dupmod
  implicit none
  type :: b_shape
  contains
    procedure :: run => b_run
  end type b_shape
contains
  subroutine hello()
    print *, 'B'
  end subroutine hello
  subroutine b_run(self)
    class(b_shape), intent(in) :: self
    print *, 'B_RUN'
  end subroutine b_run
end module dupmod
"""

_DRIVER = """\
program p
  use dupmod, only: hello
  implicit none
  call apply(hello)
  print *, 'PASS'
contains
  subroutine apply(fn)
    interface
      subroutine fn()
      end subroutine fn
    end interface
    call fn()
  end subroutine apply
end program p
"""


def _compile(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def test_procedure_actual_does_not_pull_duplicate_module_from_other_moddir(
    tmp_path: Path,
):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "mod.f90").write_text(_MOD_A)
    (tmp_path / "b" / "mod.f90").write_text(_MOD_B)
    (tmp_path / "driver.f90").write_text(_DRIVER)

    a_mod = tmp_path / "a_mod"
    b_mod = tmp_path / "b_mod"
    a_mod.mkdir()
    b_mod.mkdir()
    commands = [
        {"directory": str(tmp_path), "file": "a/mod.f90",
         "command": f"gfortran -J {a_mod} -c a/mod.f90"},
        {"directory": str(tmp_path), "file": "b/mod.f90",
         "command": f"gfortran -J {b_mod} -c b/mod.f90"},
        {"directory": str(tmp_path), "file": "driver.f90",
         "command": f"gfortran -J {a_mod} -c driver.f90"},
    ]
    cc = tmp_path / "compile_commands.json"
    cc.write_text(json.dumps(commands))

    # Fortran reference: the driver's -J selects module A, and A's `hello`
    # runs; B is compiled into its own module dir and need not be linked.
    ref_dir = tmp_path / "ref"
    ref_dir.mkdir()
    for args in (
        ["-J", str(a_mod), "-c", str(tmp_path / "a" / "mod.f90"),
         "-o", str(ref_dir / "a_mod.o")],
        ["-J", str(b_mod), "-c", str(tmp_path / "b" / "mod.f90"),
         "-o", str(ref_dir / "b_mod.o")],
        ["-J", str(a_mod), "-c", str(tmp_path / "driver.f90"),
         "-o", str(ref_dir / "driver.o")],
    ):
        result = _compile(["gfortran", *args], ref_dir)
        assert result.returncode == 0, result.stderr
    result = _compile(["gfortran", "driver.o", "a_mod.o", "-o", "ref"], ref_dir)
    assert result.returncode == 0, result.stderr
    run = _compile(["./ref"], ref_dir)
    assert run.returncode == 0, run.stderr
    assert "A" in run.stdout and "PASS" in run.stdout, run.stdout

    # Convert all three with per-file compile options.
    out = tmp_path / "gen"
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts_v2" / "run_pipeline.py"),
         "--compile-commands", str(cc), "--to-step", "transpile", "--force",
         "-o", str(out),
         str(tmp_path / "a" / "mod.f90"),
         str(tmp_path / "b" / "mod.f90"),
         str(tmp_path / "driver.f90")],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]

    driver_cpp = out / "driver.cpp"
    assert driver_cpp.is_file(), sorted(str(path) for path in out.rglob("*"))
    text = driver_cpp.read_text()
    assert "a/mod.h" in text, text[:2000]
    include_lines = [
        line for line in text.splitlines() if "#include" in line
    ]
    assert "b/mod.h" not in text, (
        "driver compiled with -J a_mod resolved `use dupmod` to module A, "
        "but the procedure actual pulled in the duplicate module from b_mod:\n"
        + "\n".join(include_lines)
    )

    # Behaviourally: driver + module A must compile, link and run. Including
    # b/mod.h makes driver.o pull in poly_bindings<b_shape> whose table
    # references `__dupmod_MOD_b_run`, an undefined reference when module B
    # is not part of the target (the production BUILD_FAIL).
    inc = [f"-I{out}", f"-I{REPO_ROOT / 'src' / 'alforce'}", "-std=c++17",
           "-fno-strict-aliasing", "-DF2C_ABI_GFORTRAN"]
    drv_obj = tmp_path / "driver.o"
    mod_obj = tmp_path / "a_mod.o"
    result = _compile(
        ["g++", *inc, "-c", str(driver_cpp), "-o", str(drv_obj)], tmp_path)
    assert result.returncode == 0, result.stderr
    result = _compile(
        ["g++", *inc, "-c", str(out / "a" / "mod.cpp"), "-o", str(mod_obj)],
        tmp_path)
    assert result.returncode == 0, result.stderr
    result = _compile(
        ["g++", str(drv_obj), str(mod_obj), "-o", str(tmp_path / "cpp_run")],
        tmp_path)
    assert result.returncode == 0, result.stderr
    run = _compile([str(tmp_path / "cpp_run")], tmp_path)
    assert run.returncode == 0, run.stderr
    assert "A" in run.stdout and "PASS" in run.stdout, run.stdout
