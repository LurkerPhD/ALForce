! gap_lhs_scalar_range_slice
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC8.f90
! Production cycle: EMG4/MITC8   Failure: BUILD_FAIL
!   (MITC8.cpp:117 — `be1.slice(f2c::range{1, 0}, str_pt_num)` has no
!    matching fortran_array<double,3>::slice overload; the same parse
!    error on a local f2c::arr lowers to `be1.col(k, f2c::range{1, 0})`
!    which also fails to compile)
! Fortran:   passes (compiles and runs, exit 0, self-check prints OK)
! alforce:   fails (generated C++ does not compile)
!
! Root cause: the assignment-target array subscript parser
! (_parse_expression_list) merges a comma-separated scalar+range pair
! `A(1,:,K)` into an open range `A(1:,K)` — the ':' swallows the
! preceding comma-separated scalar as its lo.  The 3-D LHS slice then
! lowers with one dimension missing and a bogus range{1,0} marker,
! producing a slice/col call with no matching overload -> BUILD_FAIL.
! The RHS read path parses the same `1, :` correctly
! (`bi2.slice(1, f2c::range{1, 6*elgp})`).
!
! Minimal repro: a 3-D array section write A(1,:,K) = ... on the left
! of an assignment (mirrors BE1(1,:,STR_PT_NUM) in MITC8).
      PROGRAM GAP_LHS_SCALAR_RANGE_SLICE
      IMPLICIT NONE
      INTEGER :: K, I
      REAL(8) :: BE1(3, 48, 10)
      REAL(8) :: BI1(6, 48), BI2(6, 48)
      BE1 = 0.0D0
      BI1 = 1.0D0
      BI2 = 2.0D0
      K = 2
      BE1(1,:,K) = (BI2(1,:) + BI1(1,:)) / 2.0D0
! Self-check: only row 1 of layer K gets 1.5; every other element 0.
      DO I = 1, 48
        IF (ABS(BE1(1,I,K) - 1.5D0) .GT. 1.D-14) STOP 1
        IF (ABS(BE1(2,I,K))        .GT. 1.D-14) STOP 1
        IF (ABS(BE1(3,I,K))        .GT. 1.D-14) STOP 1
        IF (ABS(BE1(1,I,1))        .GT. 1.D-14) STOP 1
        IF (ABS(BE1(1,I,3))        .GT. 1.D-14) STOP 1
      ENDDO
      PRINT *, 'LHS SCALAR-RANGE SLICE OK'
      END
