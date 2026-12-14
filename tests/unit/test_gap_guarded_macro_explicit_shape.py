"""NetCDF-Fortran nf_test4/f03tst_open_mem.F lost its C++ output in a batch.

The guarded NDIMS definition from nf_test/tests.inc (inlined below in
nf_error.F) triggers R3's unsupported shape diagnostic for DIM_NAME.
The unrelated main program declares a scalar of the same name.
"""

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_guarded_macro_explicit_shape(tmp_path):
    main = tmp_path / "open_mem.F"
    main.write_text("""\
      program ftst_open_mem
      character*4 dim_name
      parameter (dim_name='dim1')
      print *, dim_name
      end
""")
    helper = tmp_path / "nf_error.F"
    helper.write_text("""\
      subroutine error(msg)
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      character*2 DIM_NAME(NDIMS)
      character*(*) msg
      end
""")
    files = [parse_source_file(path) for path in (main, helper)]
    for parsed in files:
        assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({"fortran_compiler": "gfortran", "int_width": 4,
                                   "real_width": 4})
    result = create_full_pipeline().run(ctx, {"step": "parse", "files": files},
                                        fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    for path in (main, helper):
        assert ctx._emitted[str(path)]["cpp"].strip()
