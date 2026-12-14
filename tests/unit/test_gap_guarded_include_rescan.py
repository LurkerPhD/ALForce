"""NetCDF-Fortran nf_test/lib.F and tests.inc, including netcdf.inc.

Each function includes the same declarations. NDIMS is defined inside
the include guard but used outside it, after an ordinary declaration.
"""

from alforce.parser import production_machine
from alforce.parser.guarded import parse_token_dag
from alforce.steps.step2_preproc import _build_source_models


def test_guarded_include_does_not_rescan_whole_file_per_function(tmp_path, monkeypatch):
    (tmp_path / "tests.inc").write_text("""\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      integer nf_byte
      integer dim_len(NDIMS)
""")
    source = tmp_path / "lib.F"

    def scan_work(count):
        source.write_text("".join(
            f'      integer function f{i}()\n'
            '#include "tests.inc"\n'
            f'      f{i} = 1\n'
            '      end\n'
            for i in range(count)
        ))
        _, dag, free = _build_source_models(
            str(source), [str(tmp_path)], fc="gfortran",
            fixed_format=None, candidate_records=[],
        )
        assert not dag.diagnostics
        visits = 0

        # Count root items consumed by choice searches, independent of CPU speed.
        def counted_reversed(items):
            nonlocal visits
            for item in reversed(items):
                if items is dag.items:
                    visits += 1
                yield item

        with monkeypatch.context() as patch:
            patch.setattr(production_machine, "reversed", counted_reversed, raising=False)
            program = parse_token_dag(dag, source_path=str(source), free_format=free)
        assert len(program.items) == count
        return visits

    # Doubling the file should not quadruple the work of finding choices.
    small = scan_work(2)
    large = scan_work(4)
    assert large <= 3 * small
