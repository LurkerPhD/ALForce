! gap_module_type_component_missing_header_variant — converted entry point.
! Touches the array component's two elements AND the allocatable component,
! so the C++ translation unit needs a COMPLETE `v_tb` (hence a complete
! `v_ta`).
!
! Fortran: 通过
! alforce: 若无权威修复 → 失败 (BUILD_FAIL: 'v_ta' does not name a type)
program gap_module_type_component_missing_header_variant
  use v_b_mod
  implicit none
  type(v_tb) :: v
  v%inner(1)%k = 11
  v%inner(2)%k = 22
  allocate(v%opted)
  v%opted%k = 33
  if (v%inner(1)%k /= 11 .or. v%inner(2)%k /= 22 .or. v%opted%k /= 33) stop 1
  write(*,'(A,I0,A,I0,A,I0)') &
      'gap_module_type_component_missing_header_variant: PASS k=', &
      v%inner(1)%k, ',', v%inner(2)%k, ',', v%opted%k
end program gap_module_type_component_missing_header_variant
