! gap_fno_automatic_module_extent_array — a local automatic array whose
! explicit-shape extent references a MODULE variable that is 0 at program
! start.  Under -fno-automatic alforce hoists the local to file-scope
! `static f2c::arr<T> a(extent);` storage.  Because the extent is a module
! global, the hoisted declaration compiles fine, but its dynamic
! initialization runs in _GLOBAL__sub_I_* BEFORE main(), when the module
! variable still holds its initial value 0 -> the array is sized 0,
! data() == nullptr, and the first element write segfaults at runtime.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_COVARIANT_BASIS.f90
!   USE MODEL_STUF, ONLY : ELGP              ! ELGP = 0 initially
!   REAL(DOUBLE) :: PSH(ELGP)
!   REAL(DOUBLE) :: DPSHG(2,ELGP)
! Prod cycle: MITC_COVARIANT_BASIS  Failure: CRASHED
!   raasch_hook_k6rot_10.0.bdf segfaults in SHP2DQ (Fortran) writing the
!   PSH/DPSHG actuals passed from the converted subroutine:
!   C++ -> mitc_shape_functions_(r, s, NULL, NULL) -> NULL deref.
!
! Root cause: the lowering marks every local SAVE under -fno-automatic and
! hoists it to file scope.  A module-variable extent is file-scope safe
! (unlike a dummy-argument extent -> BUILD_FAIL, see
! gap_fno_automatic_dummy_extent_array), so the hoist compiles, but the
! file-scope static initializer reads the module variable at static-init
! time (0), not at first-call time.  Runtime crash instead of compile error.
!
! NEEDS_FNO_AUTOMATIC
! Fortran: PASS (prints G(1..4) = 2.0..8.0)
! alforce: FAIL (runtime CRASH: psh.data() == nullptr -> segfault)
      MODULE GAP_ELGP_MOD
        INTEGER, PARAMETER :: DOUBLE = 8
        INTEGER :: ELGP = 0
      END MODULE

      SUBROUTINE GAP_CALC(G)
        USE GAP_ELGP_MOD
        REAL(DOUBLE), INTENT(OUT) :: G(ELGP)
        REAL(DOUBLE) :: PSH(ELGP)
        INTEGER :: I
        DO I = 1, ELGP
          PSH(I) = DBLE(I)
          G(I) = PSH(I) * 2.0D0
        ENDDO
      END SUBROUTINE

      PROGRAM GAP_MAIN
        USE GAP_ELGP_MOD
        REAL(DOUBLE) :: G(4)
        INTEGER :: I
        ELGP = 4
        CALL GAP_CALC(G)
        DO I = 1, ELGP
          WRITE(*,'(A,I1,A,F6.1)') 'G(', I, ') = ', G(I)
        ENDDO
      END PROGRAM
