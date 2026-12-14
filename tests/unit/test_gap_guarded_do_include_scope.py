"""NetCDF-Fortran EDD sfc_pres_temp_rd (F77 and F90), no pipeline output.

The batch's first E_UNBOUND diagnostics reproduce in nf_test/test_read.F
(test_nf_inq_dimid, lines 504-533) with nf_test/tests.inc. Keep the
declarations after the macro in the include. Both bounds are defined so
neither alternative can leave the loop variable or assignment unbound.
"""

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_guarded_do_sees_locals_after_include(tmp_path):
    header = """\
#ifdef LARGE
#define NDIMS 5
#else
#define NDIMS 3
#endif
"""
    # Shorter declaration lists can mask the binding failure.
    header += "".join(f"      integer k{i}\n" for i in range(12))
    (tmp_path / "tests.inc").write_text(header)
    source = tmp_path / "dims.F"
    source.write_text("""\
      subroutine dims()
      implicit none
#include "tests.inc"
      integer i, err
      err = 0
      do 1, i = 1, NDIMS
         err = i
 1    continue
      end
""")
    parsed = parse_source_file(source)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({"fortran_compiler": "gfortran"})
    result = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]})
    assert result.ok, [(d.code, d.message) for d in result.diagnostics.errors()]
    assert ctx._emitted[str(source)]["cpp"]
