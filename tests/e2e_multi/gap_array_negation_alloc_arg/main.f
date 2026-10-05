C gap_array_negation_alloc_arg — main driver for the negated whole
C ALLOCATABLE module array passed as an actual argument.
C
C Extracted from: benchmarks/MYSTRAN/Source/LK4/EIG_GIV_MGIV.f90
C Original: CALL DSBGVX_GIV_MGIV ( ..., -BBAND, ... ) where BBAND is
C REAL(DOUBLE), ALLOCATABLE :: BBAND(:,:) in module LAPACK_DPB_MATRICES.
C
C alforce bug: in multi-file (project) mode, module-variable arrays are
C lowered to f2c::fortran_array<T,N> (gfortran descriptor) for ABI
C compatibility with remaining Fortran files.  fortran_array has NO
C unary operator-, so the negated array argument lowers to
C f2c_arg(-(F2C_ABI_MODULE(...))) -> C++ compile error (BUILD_FAIL).
C
C gfortran: OK (compile & run)
C alforce:  FAIL (C++ compile error: no match for 'operator-')
C
      PROGRAM GAP_ARRAY_NEG_ALLOC_ARG
        USE GAP_NEG_ALLOC_MOD
        REAL(8) :: B(2,2)
        ALLOCATE(ABAND(2,2))
        ALLOCATE(BBAND(2,2))
        ABAND(1,1) =  2.0D0
        ABAND(1,2) =  3.0D0
        ABAND(2,1) = -4.0D0
        ABAND(2,2) =  5.0D0
        BBAND(1,1) =  1.0D0
        BBAND(1,2) =  2.0D0
        BBAND(2,1) =  3.0D0
        BBAND(2,2) =  4.0D0
        CALL NEGATE(ABAND, -BBAND, B)
        PRINT *, 'B(1,1) = ', B(1,1)
        PRINT *, 'B(2,2) = ', B(2,2)
        IF (B(1,1) .EQ. 1.0D0 .AND. B(2,2) .EQ. 1.0D0) THEN
           PRINT *, 'PASS'
        ELSE
           PRINT *, 'FAIL: ABAND + (-BBAND) mismatch'
        END IF
      END PROGRAM

      SUBROUTINE NEGATE(X, Y, Z)
        REAL(8) :: X(2,2), Y(2,2), Z(2,2)
        INTEGER :: I, J
        DO I = 1, 2
           DO J = 1, 2
              Z(I,J) = X(I,J) + Y(I,J)
           END DO
        END DO
      END SUBROUTINE
