"""NetCDF-Fortran nf_test/util.F includes tests.inc in successive procedures.

The same include guard controls both NDIMS uses. Carrying mutually exclusive
arms into later token reads doubles the path count with each procedure.
"""

from alforce.hir.guards import Proof
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.parser.guarded import parse_token_dag
from alforce.parser.production_machine import ProductionMachine


def test_gap_infeasible_macro_paths(monkeypatch):
    header = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#define MAX_RANK 3
#define NVARS 136
#endif
      integer dim_len(NDIMS)
      character*(2+MAX_RANK) var_name(NVARS)
"""
    source = """\
      subroutine a()
#include "tests.inc"
      end
      subroutine b()
#include "tests.inc"
      end
"""
    bundle = build_source_event_bundle(
        source, "example.F", lambda name, parent: name, lambda name: header,
        fixed_form=True,
    )
    dag = token_dag_from_source_bundle(bundle, fc="gfortran", fpp=True)
    assert not dag.diagnostics

    read_token = ProductionMachine._read_token
    impossible = set()

    def check_paths(self, item, consume):
        for path in item.source_paths:
            if len(path) > 1:
                guard = self.guards.and_(*(entry.guard for entry in path))
                if self.guards.satisfiable(guard) is Proof.NO:
                    impossible.add(tuple(entry.arm_id.alternative_ordinal for entry in path))
        return read_token(self, item, consume)

    monkeypatch.setattr(ProductionMachine, "_read_token", check_paths)
    program = parse_token_dag(dag, source_path="example.F", free_format=False)
    assert len(program.items) == 2
    assert not impossible
