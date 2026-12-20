"""Deferred TBP call shadowed by an unrelated procedure of the same name in the caller module.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/xtb/spec.f90
    (``tb_h0spec``: ``procedure(get_selfenergy), deferred :: get_selfenergy``
    with abstract interface ``get_selfenergy(self, mol, bas, selfenergy)``)
  - benchmark/028-tblite/tblite/src/tblite/xtb/h0.f90
    (``tblite_xtb_h0``: ``new_hamiltonian`` calls
    ``call spec%get_selfenergy(mol, bas, self%selfenergy)`` while the same
    module defines an unrelated ``subroutine get_selfenergy(h0, id, ish_at,
    nshell, cn, cn_en, qat, selfenergy, dsedcn, dsedcn_en, dsedq)``)
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL):
    ``f2c_class_desc.h:2334:18: error: 'const struct structure_type' has no member named 'data'``
    ``f2c_class_desc.h:2334:18: error: 'const struct basis_type' has no member named 'data'``
    ``f2c_class_desc.h:2236:19: error: 'const struct structure_type' has no member named 'extent'``
    ``f2c_class_desc.h:2236:19: error: 'const struct basis_type' has no member named 'extent'``

Root cause:
  In ``src/alforce/passes/_solve_tbp.py`` (``_resolve_proc_in_dt_scope``),
  after failing to find a contained/external procedure ``proc_name`` in
  ``dt_rec.scope_id``, it immediately falls back to
  ``builder.resolve_contained_or_external_procedure(scope_id, proc_name)``
  in the *caller's* scope BEFORE checking
  ``builder.find_interface_proc(dt_rec.scope_id, proc_name)``.
  For a deferred TBP bound to an abstract interface in ``spec_m``, this picks
  the unrelated caller-module subroutine ``get_selfenergy`` instead of the
  abstract interface in ``tb_h0spec``'s defining module, so ``h0.cpp`` lowers
  scalar ``mol``/``bas`` as rank-1 assumed-shape array descriptors (calling
  ``elem_ptr_of``/``elem_extent_of`` on derived-type scalars), dereferences
  ``*(spec.ptr())``, and appends ``nullptr`` slots for the unrelated
  subroutine's optional dummies.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
module spec_m
  implicit none
  type :: mol_t
    integer :: nid = 1
  end type mol_t
  type :: bas_t
    integer :: nsh = 1
  end type bas_t
  type, abstract :: spec_t
  contains
    procedure(get_vals), deferred :: get_vals
  end type spec_t

  abstract interface
    subroutine get_vals(self, mol, bas, vals)
      import :: spec_t, mol_t, bas_t
      class(spec_t), intent(in) :: self
      type(mol_t), intent(in) :: mol
      type(bas_t), intent(in) :: bas
      real, intent(out) :: vals(:, :)
    end subroutine get_vals
  end interface
end module spec_m

module user_m
  use spec_m, only : mol_t, bas_t, spec_t
  implicit none
  type :: holder_t
    real, allocatable :: vals(:, :)
  end type holder_t
contains
  subroutine build_holder(self, mol, bas, spec)
    type(holder_t), intent(out) :: self
    type(mol_t), intent(in) :: mol
    type(bas_t), intent(in) :: bas
    class(spec_t), intent(in) :: spec
    allocate(self%vals(bas%nsh, mol%nid))
    call spec%get_vals(mol, bas, self%vals)
  end subroutine build_holder

  subroutine get_vals(h0, id, ish, extra, vals)
    type(holder_t), intent(in) :: h0
    integer, intent(in) :: id(:)
    integer, intent(in) :: ish(:)
    real, intent(in), optional :: extra(:)
    real, intent(out) :: vals(:)
    vals(:) = 0.0
    if (size(id) > 0 .and. size(ish) > 0) vals(1) = h0%vals(1, 1)
    if (present(extra)) vals(1) = vals(1) + extra(1)
  end subroutine get_vals
end module user_m
"""


def test_deferred_tbp_uses_defining_module_abstract_interface_over_caller_shadow(
    tmp_path: Path,
) -> None:
    source = tmp_path / "gap_deferred_tbp_shadow.f90"
    source.write_text(_SOURCE, encoding="utf-8")
    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_deferred_tbp_shadow.h").write_text(emitted["h"], encoding="utf-8")
    cpp_path = tmp_path / "gap_deferred_tbp_shadow.cpp"
    cpp_text = emitted["cpp"]
    cpp_path.write_text(cpp_text, encoding="utf-8")

    # Must dispatch with the abstract interface's 4-arg signature
    # (class_desc<spec_t>, mol_t, bas_t, rank-2 descriptor), not the unrelated
    # caller-module subroutine's 5-arg signature with rank-1 array descriptors.
    assert "f2c::array<mol_t, 1, f2c::abi>::from_strides" not in cpp_text
    assert "f2c::array<bas_t, 1, f2c::abi>::from_strides" not in cpp_text
    assert "f2c_arg(*(spec.ptr()))" not in cpp_text
    assert 'f2c::poly_binding_addr(spec, "get_vals")' in cpp_text

    check = subprocess.run(
        [
            "g++", "-std=c++17", "-c",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp_path),
            "-o", str(tmp_path / "gap_deferred_tbp_shadow.o"),
        ],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr
