"""NetCDF-Fortran nf_test/nf_test.F:33,215 and nf_test/tests.inc:9-121.

The driver fell back to a stub without main when linking with
f03lib_f_interfaces.cpp. The include guard ends before ENABLE_CDF5.
"""

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline


def test_program_after_guarded_include_emits_main(tmp_path):
    # The blank line inside the guard is essential to the reproducer.
    (tmp_path / "tests.inc").write_text("#ifndef SEEN\n#define SEEN\n\n#endif\n")
    source = tmp_path / "driver.F"
    source.write_text("""\
      program driver
#include "tests.inc"
#ifdef ENABLE_CDF5
      print *, 5
#endif
      print *, 1
      end
""")
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert "int main(" in ctx._emitted[str(source)]["cpp"]
