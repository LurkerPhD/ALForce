! CODEGEN_CHECK
! CHECK: HAS f2c::ext<6, 48, 4, 1, 1, 1>
! CHECK: HAS b(1, col, point)
! CHECK: HAS f2c::array<f2c_r8, 2> b(static_cast<f2c_r8*>(_p_b), std::array<int, 2>{6, n});
! CHECK: HAS b(i, j)
! CHECK: HAS f2c::ext<6, 8, 1, 1>
! CHECK: HAS da(i, j)
! CHECK: HAS a(f2c::max_double(1, x), f2c::min_double(2, y))
! CHECK: NOT .data()[
! CHECK: NOT da[
! CHECK: NOT b[
!
! A dummy whose shape is a compile-time fact is written the way Fortran is.
!
! R29-2: on the largest MYSTRAN deck the MITC shell-element family cost 5.43%
! of Fortran's instructions and 10.85% of ours against a total gap of 5.6% --
! essentially the whole remaining difference.  EMG4/MITC_ADD_TO_B.cpp was six
! statements each touching `b(k, col, point)` twice, every access running the
! variadic operator() whose offset loop reloads `_lb[d]`/`_dims[d]`, where
! gfortran folds the same access to `(k-1)+(col-1)*6+(point-1)*36`.
!
! The fix is NOT the flat spelling.  It is to put the shape where the compiler
! can fold it: a dummy whose extents and lower bounds are all literals carries
! its shape as template arguments
! (`f2c::ext<6, 48, 4, 1, 1, 1>`), whose operator() folds the offset to a
! constant -- so `b(1, col, point)` is both the readable AND the free form.
!
! What separates the two forms is WHO may be subscripted that way, and that is
! what these assertions pin together:
!
!   * a compile-time-shaped dummy emits `b(1, col, point)` with the shape in
!     `f2c::ext<...>` -- no `.data()[`, no flat arithmetic;
!   * a runtime-shaped dummy (`B(6,N)`, `N` a dummy) stays a plain
!     `f2c::array<...>` whose extents are runtime members and keeps
!     `operator()` (`b(i, j)`) -- relaxing the fold to it measured as a LOSS
!     at corpus scale, so the flat form must NOT come back;
!   * a constant-extent numeric LOCAL that is never used as a whole array is
!     an inline `f2c::ext<6, 8, 1, 1>, f2c::own` whose operator() folds, so
!     `da(i, j)` is free;
!   * a double-valued MAX/MIN index keeps operator() -- its int parameter
!     truncates a double the way a raw `[]` on data() would NOT, and a raw
!     index would address a different element (gap_arpack_lanczos_mij).
!
! `NOT .data()[` sweeps the whole unit: whichever of these paths regresses,
! the flat spelling it reaches for contains that substring.
!
! The numeric half -- that this folded access computes the SAME element the
! flat form did -- is tests/e2e_single/flat_and_operator_forms_agree.f, which
! builds and runs the statement against gfortran.
      SUBROUTINE CG_ADDT(B, POINT, COL, SCALAR, TENSOR, N, WORK)
      IMPLICIT NONE
      INTEGER N
      REAL*8, INTENT(INOUT) :: B(6,48,4)
      REAL*8, INTENT(IN)    :: TENSOR(3,3)
      REAL*8, INTENT(IN)    :: SCALAR
      REAL*8                :: WORK(N)
      INTEGER, INTENT(IN)   :: POINT, COL
      B(1,COL,POINT) = B(1,COL,POINT) + SCALAR*TENSOR(1,1)
      WORK(COL) = B(1,COL,POINT)
      END

      SUBROUTINE CG_RTE(B, N)
      IMPLICIT NONE
      INTEGER N
      REAL*8, INTENT(INOUT) :: B(6,N)
      INTEGER I, J
      DO J = 1, N
        DO I = 1, 6
          B(I,J) = 0.0D0
        ENDDO
      ENDDO
      END

      SUBROUTINE CG_LOC(N)
      IMPLICIT NONE
      INTEGER N
      REAL*8 :: DA(6,8)
      INTEGER I, J
      DO J = 1, 8
        DO I = 1, 6
          DA(I,J) = 0.0D0
        ENDDO
      ENDDO
      N = N + INT(DA(1,1))
      END

      SUBROUTINE CG_DBL(A, X, Y)
      IMPLICIT NONE
      REAL*8, INTENT(INOUT) :: A(2,2)
      REAL*8, INTENT(IN)    :: X, Y
      A(MAX(1,X), MIN(2,Y)) = 1.0D0
      END
