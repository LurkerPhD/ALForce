! gap_internal_subr_module_var_array_arg_variant — discriminating variant:
! the root-cause fix (vs the proxy patches it rules out) must handle:
!   1) a TWO-level nested internal subroutine (module → sub → internal sub)
!      whose INNER dummy is REAL — a proxy that falls back to INTEGER when
!      the child param type is unresolved would mis-deref this REAL dummy
!      (f2c_integer& instead of f2c_real&);
!   2) a module variable the internal sub sees through TWO host-association
!      hops (module USE → host sub → internal sub) — a proxy that rewrites
!      only ONE parent level would leave the bare name undeclared;
!   3) a host EXPLICIT-SHAPE dummy array (f2c::arr, not assumed-size raw
!      pointer) indexed inside the internal sub — a proxy that treats every
!      host dummy array as a raw C pointer would emit a[..] on f2c::arr and
!      fail to compile.
!
! Fortran: PASS (prints X(1..3) = 100..300 and F = 1.5)
      MODULE GAP_MSGLVL2_MOD
        INTEGER :: EIG_MSGLVL2 = 0
      END MODULE

      MODULE GAP_HOST2_MOD
        USE GAP_MSGLVL2_MOD
      CONTAINS
        SUBROUTINE GAP_HOST2(X, N)
          INTEGER :: X(3,3)
          INTEGER :: N
          REAL :: R
          R = 1.5
          CALL GAP_INNER2(N, R)
        CONTAINS
          SUBROUTINE GAP_INNER2(J, F)
            INTEGER :: J
            REAL :: F
            INTEGER :: I
            IF (EIG_MSGLVL2 > 1) THEN
              DO I = 1, J
                WRITE(*,'(A,I2,A,I4)') 'X(', I, ') = ', X(2, I)
              ENDDO
            ENDIF
            WRITE(*,'(A,F5.1)') 'F = ', F
          END SUBROUTINE
        END SUBROUTINE
      END MODULE

      PROGRAM GAP_MAIN2
        USE GAP_MSGLVL2_MOD
        USE GAP_HOST2_MOD
        INTEGER :: X(3,3)
        INTEGER :: I
        DO I = 1, 3
          X(1,I) = I * 10
          X(2,I) = I * 100
          X(3,I) = I * 1000
        ENDDO
        EIG_MSGLVL2 = 2
        CALL GAP_HOST2(X, 3)
      END PROGRAM
