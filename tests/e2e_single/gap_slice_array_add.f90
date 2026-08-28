! gap_slice_array_add
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC4.f90
! Production cycle: EMG4/MITC4   Failure: BUILD_FAIL
!   (MITC4.cpp:411 — `unit_ppe.slice(f2c::range{k+1, k+3}) =
!    unit_ppe.slice({k+1, k+3}) + normal * psh(gp) * intfac;` — no match
!    for operator+ with operand types `f2c::arr<double>::slice_proxy` and
!    `f2c::arr<double>`.)
! Fortran:   passes (compiles and runs, exit 0, self-check prints OK)
! deepf2c:   fails (generated C++ does not compile)
!
! Root cause: `A(K+1:K+3) = A(K+1:K+3) + NORMAL * SCALAR` lowers to
! `a.slice(...) = a.slice(...) + normal * psh * 4.0` — the RHS is an
! `arr<double>` and `slice_proxy + arr` has no matching operator+ ->
! BUILD_FAIL.
      PROGRAM GAP_SLICE_ARRAY_ADD
      IMPLICIT NONE
      REAL(8) :: UNIT_PPE(6), NORMAL(3)
      REAL(8) :: PSH
      INTEGER :: K, I
      UNIT_PPE = 0.0D0
      NORMAL = 2.0D0
      PSH = 3.0D0
      K = 0
      UNIT_PPE(K+1:K+3) = UNIT_PPE(K+1:K+3) + NORMAL * PSH * 4.0D0
! Self-check: first 3 elements = 2*3*4 = 24, last 3 stay 0.
      DO I = 1, 3
        IF (ABS(UNIT_PPE(I) - 24.0D0) .GT. 1.D-14) STOP 1
      ENDDO
      DO I = 4, 6
        IF (ABS(UNIT_PPE(I)) .GT. 1.D-14) STOP 1
      ENDDO
      PRINT *, 'SLICE ARRAY ADD OK'
      END
