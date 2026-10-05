! gap_module_alloc_char_array_len — converted unit that imports the
! ALLOCATABLE CHARACTER array CROW from the external (native) module MOD_A
! and evaluates LEN(CROW) — exactly the
! `MB_ALLOCATED = REAL(BYTE)*REAL(LEN(CROW))*REAL(NDOFG)/ONEPP6` pattern in
! ALLOCATE_TEMPLATE.f90.
!
! Fortran:   PASS (LEN(CROW) == 1 → driver prints 'LEN_OK')
! alforce:   FAIL (BUILD_FAIL — f2c::len has no overload for
!           f2c::fortran_array<f2c::fstring<1>, 1>: 'no matching function
!           for call to len(...)'; see header comments in mod_a.f90)
subroutine check_len(l)
  use mod_a, only: crow
  implicit none
  integer, intent(out) :: l
  l = len(crow)
end subroutine check_len
