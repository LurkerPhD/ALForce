! gap_save_hoist_intrinsic_collision.f
! Two subroutines each declare a local variable named NINT (=4, implicitly
! SAVE) that collides with the Fortran intrinsic NINT.  deepf2c mangles such
! names to nint_ (decl_resolution intrinsic-collision suffix), then hoists
! the SAVE'd local to file scope per unit.  The cross-unit dedup check in
! _hoist_unit_saves compares the raw Fortran name ('nint') against the
! file_static_vars set that stores the mangled name ('nint_'), so the second
! subroutine's nint_ is hoisted again -> duplicate file-scope static
! definition -> C++ BUILD_FAIL (redefinition of 'nint_').
      SUBROUTINE FOO
      INTEGER :: NINT = 4
      WRITE(*,*) 'FOO NINT=', NINT
      END SUBROUTINE FOO

      SUBROUTINE BAR
      INTEGER :: NINT = 4
      WRITE(*,*) 'BAR NINT=', NINT
      END SUBROUTINE BAR

      PROGRAM MAIN
      CALL FOO
      CALL BAR
      END PROGRAM MAIN
