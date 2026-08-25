! gap_save_hoist_intrinsic_collision_variant.f
! Discriminating variant: three subroutines declare a local variable named
! DIM (=4, implicitly SAVE) that collides with the Fortran intrinsic DIM.
!  - ALPHA mutates its DIM to 11 — a proxy fix that shares one file-scope
!    static across units would leak 11 into BETA/GAMMA (DIFF), while the
!    correct per-unit local keeps them at 4.
!  - BETA/GAMMA prove the dedup is generic (any intrinsic-collision name,
!    any number of units), not a NINT-specific special case.
      SUBROUTINE ALPHA
      INTEGER :: DIM = 4
      DIM = 11
      WRITE(*,*) 'ALPHA DIM=', DIM
      END SUBROUTINE ALPHA

      SUBROUTINE BETA
      INTEGER :: DIM = 4
      WRITE(*,*) 'BETA DIM=', DIM
      END SUBROUTINE BETA

      SUBROUTINE GAMMA
      INTEGER :: DIM = 4
      WRITE(*,*) 'GAMMA DIM=', DIM
      END SUBROUTINE GAMMA

      PROGRAM MAIN
      CALL ALPHA
      CALL BETA
      CALL GAMMA
      END PROGRAM MAIN
