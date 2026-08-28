! gap_write_ido_capture_char_array_variant — consumer subroutine (see
! mod.f90 header).  USE-imported module REAL array RV(0:49); WRITE with an
! implied-DO.  deepf2c without the fix emits
!   f2c::ido(0, 49, [=](f2c_integer i){ return rv[(i - 0)]; })
! where rv is the local reference alias of the raw C array extern
! f2c_real F2C_ABI_MODULE(gap_vmod, rv)[] → "capture by copy of
! incomplete type 'float []'" (g++), mirroring the CHARACTER gap.
      SUBROUTINE GAP_SUB
      USE GAP_VMOD
      IMPLICIT NONE
      INTEGER :: I
      DO I = 0, 49
         RV(I) = REAL(I) * 0.5
      END DO
      WRITE(*,'(1X,50F10.1)') (RV(I),I=0,49)
      PRINT *, 'PASS'
      END SUBROUTINE GAP_SUB
