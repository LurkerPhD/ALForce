"""Regression: ``USE <module>, ONLY: <var>`` where the defining module is NOT
among the converted HIR units must still record <var> as an imported name.

Source: benchmarks/MYSTRAN/Source/ARPACK/ARPACK_INFO_MSG.f90
Prod cycle: ARPACK_INFO_MSG   Failure: BUILD_FAIL
  ARPACK_INFO_MSG.cpp: error: 'fatal_err' was not declared in this scope
  (likewise err / f06 / ndofl / warn_err / supwarn — all USE-imported module
   data variables whose defining modules SCONTR.f03 / IOUNT1.f90 / PARAMS.f90
   / MODEL_STUF.f03 stay native Fortran in the edd loop).

Root cause: ModuleUsePass._collect_module_vars only scans MODULE units that
are present in ``ctx.hir_units``.  When the imported variable's defining
module is external (not converted), ``module_vars[module_name]`` is absent,
so ``_use_imported_names`` iterates an empty ``mod_vars`` and drops the
ONLY-list names entirely — ``module_use_map`` records nothing for the unit.
Lowering (lower_to_cppir.py ``_prep_unit_declared``) then finds no imported
names and emits a bare reference ``fatal_err = fatal_err + 1`` with no
``extern`` declaration, which g++ rejects.

The ONLY-list names are already carried on the HirUseStmt as rename_pairs
(each simple name becomes ``(name, name)`` — parser.py ``_parse_use_rename_list``),
so the import set is derivable from the USE statement itself even when the
module's variable list is unavailable.
"""

import pytest

from src.passes.infrastructure import PassContext
from src.passes.module_use_pass import ModuleUsePass
from src.hir.nodes import HirUnit, HirUnitKind, HirDeclaration, HirSymbol, HirUseStmt
from src.cpp_ir.cpp_types import CppFundamentalType


def _sub(name, body):
    return HirUnit(kind=HirUnitKind.SUBROUTINE, name=name, file_id="t.f90",
                   body=body)


def _module(name, body):
    return HirUnit(kind=HirUnitKind.MODULE, name=name, file_id="t.f90",
                   body=body)


def _use_only(module_name, *names):
    return HirUseStmt(module_name=module_name, only_flag=True,
                      rename_pairs=[(n, n) for n in names])


class TestExternalModuleUseOnly:
    def test_external_module_only_var_recorded_as_import(self):
        """USE <ext>, ONLY: fatal_err (module absent) must still import fatal_err."""
        sub = _sub("bump", [_use_only("counter_mod", "fatal_err")])
        ctx = PassContext()
        ctx.hir_units = [sub]
        ModuleUsePass().run(ctx, {})

        imports = ctx.module_use_map.get(("t.f90", "bump"), [])
        assert "fatal_err" in imports, (
            "USE <module>, ONLY: <var> with the defining module absent must "
            "still record <var> in module_use_map so lowering can emit an "
            "extern declaration instead of a bare reference"
        )

    def test_same_file_module_only_var_recorded(self):
        """Positive control: module present → ONLY var imported (must not regress)."""
        mod = _module("counter_mod", [
            HirDeclaration(
                var_type="INTEGER",
                variables=[HirSymbol(name="fatal_err", cpp_name="fatal_err",
                                     cpp_type=CppFundamentalType("f2c_integer", 4))],
                attributes=[],
            )
        ])
        sub = _sub("bump", [_use_only("counter_mod", "fatal_err")])
        ctx = PassContext()
        ctx.hir_units = [mod, sub]
        ModuleUsePass().run(ctx, {})

        imports = ctx.module_use_map.get(("t.f90", "bump"), [])
        assert "fatal_err" in imports
