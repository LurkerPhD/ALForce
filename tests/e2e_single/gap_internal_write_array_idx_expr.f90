! gap_internal_write_array_idx_expr.f90
! WRITE to a CHARACTER array element whose subscript is an arithmetic
! expression (e.g. ICARD(I,J+3)) leaks the HIR repr of that subscript
! expression (HirBinaryOp(...)) into the generated C++ text, so the
! generated code fails to compile (BUILD_FAIL).  Simple-variable or
! constant subscripts (ICARD(I,2), ICARD(I,J)) do not trigger it.
!
! This pattern comes from MYSTRAN WRITE_USERIN_BD_CARDS:
!   WRITE(ICARD(I,J+3),204) RGRID(I,J)
!   WRITE(ICARD(I,J+6),204) RCORD(ICORD,J+9)

PROGRAM GAP
  IMPLICIT NONE
  INTEGER :: I, J
  CHARACTER(LEN=8) :: ICARD(5,9)
  REAL :: RGRID(5,3)

  DO I=1,5
    DO J=1,3
      RGRID(I,J) = 10.0*REAL(I) + REAL(J)
      WRITE(ICARD(I,J+3),'(G8.1)') RGRID(I,J)
    ENDDO
  ENDDO

  PRINT *, 'OK'
  PRINT *, ICARD(1,4)
  PRINT *, ICARD(5,6)
END PROGRAM
