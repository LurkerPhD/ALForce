"""NetCDF-Fortran nf_test/util.F includes tests.inc in each procedure.

The NDIMS definition is guarded, but DIM_LEN(NDIMS) follows the guard.
"""

from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.parser import production_cursor
from alforce.parser.source_cursor_adapter import build_canonical_source_input


def test_cursor_validation_scales_with_repeated_includes(monkeypatch):
    header = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      integer dim_len(NDIMS)
"""

    def scan_work(count):
        source = "".join(
            f"      subroutine s{i}(nok)\n"
            "      integer nok\n"
            '#include "tests.inc"\n'
            "      end\n"
            for i in range(count)
        )
        path = "example.F"
        bundle = build_source_event_bundle(
            source, path, lambda name, parent: name, lambda name: header,
            fixed_form=True,
        )
        dag = token_dag_from_source_bundle(bundle, fixed_form=True)
        assert not dag.diagnostics
        visits = 0

        # Measure root items visited during cursor validation, independent of CPU speed.
        def counted_reversed(items):
            nonlocal visits
            for item in reversed(items):
                if items is dag.items:
                    visits += 1
                yield item

        with monkeypatch.context() as patch:
            patch.setattr(production_cursor, "reversed", counted_reversed, raising=False)
            cursor = build_canonical_source_input(dag, path, dag.normalization)
        assert sum(isinstance(item, production_cursor.CanonicalTokenChoice)
                   for item in cursor.items) == count
        return visits

    # Doubling the number of procedures should not quadruple validation work.
    small = scan_work(2)
    large = scan_work(4)
    assert large <= 3 * small
