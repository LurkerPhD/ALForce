"""NetCDF-Fortran nf_test/util.F includes tests.inc in successive procedures.

NDIMS is defined inside the include guard and used outside it. Parsing a
later procedure should not repeatedly hash all earlier syntax trees.
"""

from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.parser import production_values
from alforce.parser.guarded import parse_token_dag


def test_guarded_include_rehash_work(monkeypatch):
    header = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      integer dim_len(NDIMS)
"""

    def hash_work(count):
        source = "".join(
            f"      subroutine s{i}()\n"
            '#include "tests.inc"\n'
            "      end\n"
            for i in range(count)
        )
        bundle = build_source_event_bundle(
            source, "example.F", lambda name, parent: name, lambda name: header,
            fixed_form=True,
        )
        dag = token_dag_from_source_bundle(bundle, fc="gfortran", fpp=True)
        assert not dag.diagnostics
        visits = 0

        # Count tuple elements walked by _iterative_syntax_hash, not wall time.
        def counted_reversed(items):
            nonlocal visits
            visits += len(items)
            return reversed(items)

        with monkeypatch.context() as patch:
            patch.setattr(production_values, "reversed", counted_reversed, raising=False)
            program = parse_token_dag(dag, source_path="example.F", free_format=False)
        assert [unit.name for unit in program.items] == [f"s{i}" for i in range(count)]
        assert all(len(unit.body) == 1 for unit in program.items)
        return visits

    # Allow overhead for doubling the input, but reject quadratic traversal.
    small = hash_work(2)
    large = hash_work(4)
    assert large <= 3 * small
