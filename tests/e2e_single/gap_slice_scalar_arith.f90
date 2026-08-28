! gap_slice_scalar_arith
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC4.f90
! Production cycle: EMG4/MITC4   Failure: BUILD_FAIL
!   (MITC4.cpp:203/205 — `cte.slice(f2c::range{4,6}) = cte.slice({4,6}) / 2.0;`
!    and `... * 2.0;` — no match for operator/ and operator* with operand
!    types `f2c::arr<double>::slice_proxy` and `double`.  Same class at
!    MITC4.cpp:216/416: slice * scalar expression.)
! Fortran:   passes (compiles and runs, exit 0, self-check prints OK)
! deepf2c:   fails (generated C++ does not compile)
!
! Root cause: array-section arithmetic `A(4:6) = A(4:6) / 2.0` lowers to
! `a.slice({4,6}) / 2.0`, but `f2c::arr<T>::slice_proxy` defines no
! operator/(slice, scalar) or operator*(slice, scalar) -> BUILD_FAIL.
      PROGRAM GAP_SLICE_SCALAR_ARITH
      IMPLICIT NONE
      REAL(8) :: CTE(6)
      INTEGER :: I
      CTE = 10.0D0
      CTE(4:6) = CTE(4:6) / 2.0D0
      CTE(4:6) = CTE(4:6) * 2.0D0
! Self-check: /2 then *2 cancels -> all elements remain 10.
      DO I = 1, 6
        IF (ABS(CTE(I) - 10.0D0) .GT. 1.D-14) STOP 1
      ENDDO
      PRINT *, 'SLICE SCALAR ARITH OK'
      END
