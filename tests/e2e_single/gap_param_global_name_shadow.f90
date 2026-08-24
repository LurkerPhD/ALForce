! gap_param_global_name_shadow — a PARAMETER array in one program unit
! shadows a same-named local array in another unit of the same file.
! The local array is passed as a call argument; deepf2c classifies it as a
! bare C array (because ctx.param_globals holds the other unit's PARAMETER
! array of the same name) and emits the f2c::arr object itself instead of
! .data(), which cannot convert to the callee's void* ABI parameter
! (BUILD_FAIL: cannot convert 'f2c::arr<int, 1>' to 'void*').
PROGRAM MAIN
  IMPLICIT NONE
  CALL POLLUTER()
  CALL USER()
END PROGRAM

SUBROUTINE POLLUTER
  INTEGER, PARAMETER :: ID(4) = (/2, 3, 5, 7/)
  WRITE(*,*) ID
END SUBROUTINE

SUBROUTINE USER
  INTEGER :: ID(4)
  ID(1) = 2
  ID(2) = 3
  ID(3) = 5
  ID(4) = 7
  CALL PRINTER(ID, 4)
END SUBROUTINE

SUBROUTINE PRINTER(ARR, N)
  INTEGER :: ARR(N)
  INTEGER :: N
  WRITE(*,*) 'ARR:', ARR
END SUBROUTINE
