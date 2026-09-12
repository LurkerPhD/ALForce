! gap_native_module_scope_kind — native Fortran entry point.  Reports, for each
! kind-selected module-scope variable imported from the native module, whether
! the converted unit still agrees with its initialising literal.
!
! Fortran: both match.  The 4-byte and 8-byte cases deliberately use a value
! (1/3) whose low-half reinterpretation differs, so a width mistake cannot
! pass by luck.
program driver
  implicit none
  integer :: m_dp, m_sp
  call check_kind(m_dp, m_sp)
  write(6, '(a,i0)') 'REAL(dp) module-scope var matches: ', m_dp
  write(6, '(a,i0)') 'REAL(sp) module-scope var matches: ', m_sp
end program driver
