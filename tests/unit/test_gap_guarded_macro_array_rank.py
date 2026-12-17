"""NetCDF-Fortran nf_test/nf_error.F, with tests.inc inlined.

Both bounds use NDIMS defined inside the include guard. The parser keeps
appending dimensions to dim_name as it consumes subsequent statements.
"""

from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.parser.guarded import parse_token_dag
from alforce.parser.production_machine import DeclarationFrame, MachineStackTable


def test_guarded_macro_bounds_stay_in_their_own_declaration(monkeypatch):
    source = """\
      subroutine error(msg)
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      character*2 dim_name(NDIMS)
      integer dim_len(NDIMS)
      end
"""
    path = "/src/error.F"
    bundle = build_source_event_bundle(
        source, path, lambda *_: None, lambda _: None, fixed_form=True,
    )
    dag = token_dag_from_source_bundle(bundle, fc="gfortran", fpp=True)
    assert not dag.diagnostics

    # Catch the first spurious dimension without needing a large file or timer.
    update = MachineStackTable.update

    def check_rank(self, reference, frame, **kwargs):
        if isinstance(frame, DeclarationFrame):
            assert len(frame.current_dims) <= 1, frame.current_var_name
        return update(self, reference, frame, **kwargs)

    monkeypatch.setattr(MachineStackTable, "update", check_rank)
    unit, = parse_token_dag(dag, source_path=path, free_format=False).items
    assert [(v.name, len(v.dimension)) for decl in unit.body for v in decl.variables] == [
        ("dim_name", 1), ("dim_len", 1),
    ]
