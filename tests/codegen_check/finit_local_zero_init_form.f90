! CODEGEN_CHECK
! CHECK[GFORTRAN]: HAS f2c::array<f2c_r8, 1, f2c::ext<4, 1>, f2c::own> w = {};
! CHECK[GFORTRAN]: HAS f2c::array<f2c_r8, 2, f2c::ext<3, 4, 1, 1>, f2c::own> a2 = {};
! CHECK[GFORTRAN]: HAS f2c::array<f2c::fstring<4>, 2> names({3, 2}, f2c::fstring<4>{});
! CHECK[IFORT]: HAS f2c::array<f2c_r8, 1, f2c::ext<4, 1>, f2c::own> w;
! CHECK[IFORT]: HAS f2c::array<f2c_r8, 2, f2c::ext<3, 4, 1, 1>, f2c::own> a2;
! CHECK[IFORT]: NOT a2 = {}
! CHECK: HAS f2c::array<t> arr(3);
! CHECK[I4]: HAS f2c_i4 i = {0};
! CHECK[I8]: HAS f2c_i8 i = {0};
! CHECK: HAS f2c_r8 x = {0};
! CHECK[I4]: HAS f2c_l4 l = {0};
! CHECK[I8]: HAS f2c_l8 l = {0};
! CHECK: NOT , t{})
!
! A local array's declaration must follow the reference build's
! -finit-local-zero flag, not alforce's own policy.  gfortran does NOT zero
! local arrays by default; the flag is opt-in.  alforce instead zero-filled
! every owning arr constructor unconditionally and paid 1.23B instructions per
! deck where the reference pays 0.18B for the identical 3,956,041 allocation
! calls (R28-7).
!
! The emitter passes --finit-local-zero to the pipeline for GFORTRAN configs
! only (tests/cmake/alforce_test.cmake: alforce_pipeline_cmd mirrors the
! reference build's flag), so the flag's own spelling is a COMPILER-qualified
! assertion -- not a shape that merely happens to differ by flag:
!
!   gfortran (flag on)  f2c::array<f2c_r8> w({4}, f2c_r8{});
!   ifort    (flag off) f2c::array<f2c_r8> w(4);
!
! What must NOT appear, ever, under the flag-on form: any OTHER initializer.
! The derived-type array is the control -- gfortran's -finit-local-zero is a
! no-op for derived types (-finit-derived is a separate switch), so
! ``f2c::array<t> arr(3);`` stays unfilled in both configs.
!
! The scalar half is NOT flag-dependent: C++ value-initialization already
! gives LOGICAL false and CHARACTER null bytes, and the arithmetic locals are
! written ``= {0}`` in both builds, so no compiler qualifier is needed.
!
! DATA semantics is DEFINED behaviour (unlisted elements stay zero) and is
! covered by tests/e2e_single/data_initializer_zeroes_unmentioned.f90, which
! runs the program; this check only pins the emitted declaration forms.
module fnl_mt
  implicit none
  type :: t
    real*8 :: a
    real*8 :: b(8)
  end type t
end module fnl_mt

subroutine fnl_fill(w, n)
  implicit none
  integer, intent(in) :: n
  real*8, intent(out) :: w(n)
  integer :: i
  do i = 1, n
    w(i) = real(i)
  enddo
end subroutine fnl_fill

subroutine fnl_use(p)
  use fnl_mt
  implicit none
  real*8, intent(inout) :: p
  real*8 :: w(4)
  real*8 :: a2(3, 4)
  character*4 :: names(3, 2)
  type(t) :: arr(3)
  integer :: i
  real*8 :: x
  logical :: l
  call fnl_fill(w, 4)
  call fnl_fill(a2, 12)
  names(1, 1) = 'ab'
  arr(1)%a = 1.0d0
  i = 0
  x = 0.0d0
  l = .false.
  p = w(1) + a2(1, 1) + x + arr(1)%a
  if (l) p = p + i
  if (names(1, 1)(1:1) == 'a') p = p + 0.5d0
end subroutine fnl_use
