! gap_use_only_internal_module_var — a module that IS part of the converted
! input set (like SCONTR / IOUNT1 / PARAMS / MODEL_STUF in the MYSTRAN
! pipeline, which run_pipeline.py receives but whose stems stay native
! Fortran in the mixed build).  It is a pure-data module (no procedures), so
! its own .cpp lowers to an empty translation unit.
module gap_use_only_internal_mod
  implicit none
  integer :: fatal_err = 0
end module gap_use_only_internal_mod
