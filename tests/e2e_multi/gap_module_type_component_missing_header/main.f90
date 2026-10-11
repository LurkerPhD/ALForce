! gap_module_type_component_missing_header — converted entry point.  Touches the
! nested component so the C++ build must see a COMPLETE `tb` (hence a complete
! `ta`): the struct definition in b_mod.h is the only place that names it.
!
! Fortran:   通过 (prints the nested component, exit 0)
! alforce:   失败 (BUILD_FAIL: 'ta' does not name a type)
program gap_module_type_component_missing_header
  use b_mod
  implicit none
  type(tb) :: v
  v%inner%k = 11
  if (v%inner%k /= 11) stop 1
  write(*,'(A,I0)') 'gap_module_type_component_missing_header: PASS k=', v%inner%k
end program gap_module_type_component_missing_header
