PROGRAM MAIN
! Fortran consumer (analogous to MYSTRAN's Interfaces .f90 units): stays
! Fortran while GAP_DOF_LIKE is converted to C++.  It needs
! gap_dof_like.mod, which is missing because the stub chain above
! failed — compile error:
!   Fatal Error: Cannot open module file 'gap_dof_like.mod'
!                 for reading at (1): No such file or directory
  USE GAP_DOF_LIKE
  IMPLICIT NONE
  WRITE(*, '(A)') 'gap_module_stub_implied_do_init_ok'
END PROGRAM MAIN
