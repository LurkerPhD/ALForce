! gap_write_ido_capture_char_array — consumer subroutine (see mod.f90
! header).  USE-imported module CHARACTER array COMM(0:49); WRITE with an
! implied-DO.  alforce emits f2c::ido(0, 49, [=](f2c_integer i){ return
! comm[(i - 0)]; }) — the [=] capture of the raw C array extern
! f2c::fstring<1> F2C_ABI_MODULE(gap_mod, comm)[] fails to compile.
      SUBROUTINE GAP_SUB
      USE GAP_MOD
      IMPLICIT NONE
      INTEGER :: I
      DO I = 0, 49
         COMM(I) = char(65+mod(I,26))
      END DO
      WRITE(*,'(1X,50A1)') (COMM(I),I=0,49)
      PRINT *, 'PASS'
      END SUBROUTINE GAP_SUB
