! gap_internal_subr_module_var_array_arg — a CONTAINS-internal subroutine
! that, via host association, reads a MODULE variable and indexes the host's
! dummy ARRAY argument. alforce lowers the internal subroutine to a lambda,
! but inside the lambda it emits the module variable as a BARE name (no
! F2C_ABI_MODULE(...) qualifier) and emits the host dummy-array indexing as a
! FUNCTION CALL on the raw pointer -> g++ BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/Modules/ARPACK/ARPACK_LANCZOS_EIG.f
!   MODULE ARPACK_LANCZOS_EIG
!     USE MODEL_STUF, ONLY : EIG_MSGLVL        ! module-level USE
!     USE SCONTR, ONLY : SOL_NAME
!   ...
!   SUBROUTINE DSBAND(... RFAC ...)
!     ...
!     CONTAINS
!       SUBROUTINE ARP_DEB(WHICH, N, IDO, IPNTR)   ! internal subroutine
!         IF (EIG_MSGLVL > 1) THEN                 ! module var via host assoc
!           IF (SOL_NAME(1:8) == 'BUCKLING') THEN
!             ...
!             WRITE(F06,98723) J, RFAC(IMID,J), ... ! host dummy array arg
! Prod cycle: ARPACK_LANCZOS_EIG  Failure: BUILD_FAIL
!   ARPACK_LANCZOS_EIG.cpp:296: error: 'eig_msglvl' was not declared in this
!     scope; did you mean 'msglvl'?
!   ARPACK_LANCZOS_EIG.cpp:297: error: 'sol_name' was not declared in this
!     scope; did you mean 'subr_name'?
!   ARPACK_LANCZOS_EIG.cpp:319: error: expression cannot be used as a function
!      ... rfac(imid, j) ...
!
! Root cause: internal-subroutine lowering builds a capturing lambda but the
! symbol-resolution pass inside the lambda loses the module qualifier for
! host-visible module variables (bare `eig_msglvl` instead of
! `F2C_ABI_MODULE(model_stuf, eig_msglvl)`) and treats a host dummy array
! argument (restored as a raw pointer) as a callable -> `a(imid, i)` is
! emitted as a function call instead of an element access.
!
! Fortran: PASS (prints A(1..3) = 10..30)
! alforce: FAIL (generated C++ does not compile: 'eig_msglvl' not declared,
!          'j' not declared, 'a(imid, i)' expression cannot be used as a function)
      MODULE GAP_MSGLVL_MOD
        INTEGER :: EIG_MSGLVL = 0
      END MODULE

      MODULE GAP_HOST_MOD
        USE GAP_MSGLVL_MOD
      CONTAINS
        SUBROUTINE GAP_HOST(A, N, LDA)
          INTEGER :: A(LDA,*)
          INTEGER :: N, LDA, IMID
          IMID = 1
          CALL GAP_INNER(N)
        CONTAINS
          SUBROUTINE GAP_INNER(J)
            INTEGER :: J
            INTEGER :: I
            IF (EIG_MSGLVL > 1) THEN
              DO I = 1, J
                WRITE(*,'(A,I2,A,I6)') 'A(', I, ') = ', A(IMID, I)
              ENDDO
            ENDIF
          END SUBROUTINE
        END SUBROUTINE
      END MODULE

      PROGRAM GAP_MAIN
        USE GAP_MSGLVL_MOD
        USE GAP_HOST_MOD
        INTEGER :: A(2,3)
        INTEGER :: I
        DO I = 1, 3
          A(1,I) = I * 10
          A(2,I) = I * 100
        ENDDO
        EIG_MSGLVL = 2
        CALL GAP_HOST(A, 3, 2)
      END PROGRAM
