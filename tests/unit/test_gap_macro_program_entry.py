"""NetCDF-Fortran nf_test/{ftest,nf_test}.F lost main in fallback stubs."""

from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker_live


def _check_program(path, defines=()):
    models = {}
    info = {
        "id": "driver",
        "path": str(path),
        "flags": {"compiler": "gfortran", "defines": list(defines)},
        "external_macro_candidate_sets": [{
            "candidate_source_kind": "compile_commands",
            "operations": list(defines),
            "candidate_universe_complete": False,
        }] if defines else [],
    }
    record = _build_preproc_file_record(
        info, [str(path.parent)], "gfortran", live_models_out=models,
    )
    result = _parse_file_worker_live(record, models["driver"], include_checkpoint=False)
    assert result["status"] == "ok", result["errors"]
    assert any(unit["__type__"] == "Program" and unit["name"] == "driver"
               for unit in result["units"])


def test_active_type_macros_in_following_subroutine(tmp_path):
    # ftest.F uses both types after the main program. The active build
    # supplies their definitions even though other configurations are unknown.
    path = tmp_path / "driver.F"
    path.write_text("""\
      program driver
      call check()
      end
      subroutine check()
      NCSHORT_T shval(2)
      NCBYTE_T bytval(2)
      end
""")
    _check_program(path, ("-DNCBYTE_T=byte", "-DNCSHORT_T=integer*2"))


def test_shared_guard_in_array_bounds_and_character_length(tmp_path):
    # nf_test.F includes tests.inc. Lines 142-144 share one guard across
    # two array bounds and a length expression outside the include guard.
    (tmp_path / "tests.inc").write_text("""\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#define MAX_RANK 3
#endif
      character*2 dim_name(NDIMS)
      integer dim_len(NDIMS)
      character*(2+MAX_RANK) var_name
""")
    path = tmp_path / "driver.F"
    path.write_text("""\
      program driver
#include "tests.inc"
      end
""")
    _check_program(path)
