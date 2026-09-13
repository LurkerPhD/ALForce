! gap_elsewhere_call_missing_include — a cross-file function call that appears
! ONLY inside an ELSEWHERE branch loses its #include in the generated C++.
!
! The identical call one construct away (in the WHERE body) gets its include
! and compiles; from the ELSEWHERE branch the generated .cpp calls
! F2C_ABI_PROC(gap_wf) with no declaration in scope, so the C++ executable
! does not build:
!
!     error: 'gap_wf_' was not declared in this scope
!
! Both this file and gap_wf.f90 are converted, so the include is what makes
! the callee visible.  driver.f90 stays native Fortran.
!
! ROW selects the branch at run time so the executable also exercises both
! paths; the BUILD is what fails before the fix.
      SUBROUTINE GAP_WE ( ROW )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: ROW
      REAL A(4)
      INTEGER N
      A = 0.0
      N = 3
      IF (ROW .EQ. 1) THEN
         WHERE (A .GT. 1.0)
            A = 1.0
         END WHERE
      ELSE
         WHERE (A .GT. 1.0)
            A = 1.0
         ELSEWHERE
            A(3) = GAP_WF ( N )
         END WHERE
      END IF
      WRITE(*,*) 'GAP_WE row=', ROW, ' A(1)=', A(1), ' A(3)=', A(3)
      END SUBROUTINE GAP_WE
