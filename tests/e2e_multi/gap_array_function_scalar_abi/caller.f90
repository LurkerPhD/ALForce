! gap_array_function_scalar_abi — converted unit calling an external
! array-valued function, mirroring MITC_TRANSFORM_CONTRAVARIANT_TO_LOCAL:
!   E = MITC4_CARTESIAN_LOCAL_BASIS(R, S, T)   ! E is REAL(DOUBLE) E(3,3)
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_TRANSFORM_CONTRAVARIANT_TO_LOCAL.f90
!   CALL MITC_COVARIANT_BASIS( R, S, T, G )
!   CALL MITC_CONTRAVARIANT_BASIS( G, G_CONTRA )
!   E = MITC4_CARTESIAN_LOCAL_BASIS(R, S, T)
!   CALL MATMULT_FFF_T (E, G_CONTRA, 3, 3, 3, TRANSFORM)
!   CALL MITC_TRANSFORM_B( TRANSFORM, B)
!
! Prod cycle: EMG4/MITC_TRANSFORM_CONTRAVARIANT_TO_LOCAL  Failure: CRASHED
!   raasch_hook_k6rot_10.0.bdf (CQUAD4/MITC4 plate) crashed after this stem
!   went .cpp.  MITC4_CARTESIAN_LOCAL_BASIS (the array-valued function)
!   stayed native Fortran, so the converted caller linked against the
!   gfortran array-function ABI.
!
! Root cause: deepf2c lowers an array-valued external function to a scalar
! ABI.  The caller is emitted as `e = fn(r, s, t)` with fn declared
! `f2c_r8 fn(void*, void*, void*)` (3 pointer args, scalar return in xmm0),
! but gfortran's array-function ABI is `void fn_(ret_ptr, r, s, t)` — the
! function result is passed back through a hidden first argument.  The
! mismatched call writes the 3x3 result over the caller's argument area /
! stack → SIGSEGV.
!
! deepf2c:   FAIL (C++ exe SIGSEGV, exit 139)
! Fortran:   PASS (prints E11=1 E22=2 E33=3)
      SUBROUTINE CALLER()
      IMPLICIT NONE
      REAL(8) :: E(3,3)
      REAL(8) :: R8, S8, T8
      INTERFACE
        FUNCTION ARRFN( R, S, T )
          REAL(8) :: ARRFN(3,3)
          REAL(8), INTENT(IN) :: R, S, T
        END FUNCTION
      END INTERFACE
      R8 = 1.0E0
      S8 = 2.0E0
      T8 = 3.0E0
      E = ARRFN(R8, S8, T8)
      WRITE(*,*) 'E11=', E(1,1)
      WRITE(*,*) 'E22=', E(2,2)
      WRITE(*,*) 'E33=', E(3,3)
      IF (ABS(E(1,1)-1.0D0).LT.1.0D-12 .AND. ABS(E(2,2)-2.0D0).LT.1.0D-12 .AND. ABS(E(3,3)-3.0D0).LT.1.0D-12) THEN
        WRITE(*,*) 'PASS: gap_array_function_scalar_abi'
      ELSE
        WRITE(*,*) 'FAIL: gap_array_function_scalar_abi'
      END IF
      END
