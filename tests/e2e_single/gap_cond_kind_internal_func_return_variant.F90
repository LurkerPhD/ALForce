! gap_cond_kind_internal_func_return_variant.F90
! Discriminating variant for gap_cond_kind_internal_func_return.
! Exercises four axes that proxy fixes fail on:
!   1. Internal function returning an explicit-shape array real(wp) :: v(2)
!      (res_val_static_arr in lower_bound_procedure; fails if only
!      lower_bound_internal_lambdas is patched without fixing res_val_static_arr).
!   2. Mutually recursive internal functions ping(k, x) <-> pong(k, x)
!      returning scalar real(wp) (defeats auto-deduction proxy and
!      direct-recursion-only proxy).
!   3. Recursive internal function returning an allocatable array
!      real(wp), allocatable :: a(:) (exercises std::function<guarded-template-type(...)>).
!   4. Internal function inside a PROGRAM host (exercises bound_unit.py caller).

module gap_ck_ifrv_kinds_m
  use, intrinsic :: iso_fortran_env
  implicit none
#ifdef REAL32
  integer, parameter :: wp = real32
#elif REAL64
  integer, parameter :: wp = real64
#else
  integer, parameter :: wp = real64
#endif
end module gap_ck_ifrv_kinds_m

module gap_ck_ifrv_sub_m
  use gap_ck_ifrv_kinds_m
  implicit none
contains

  subroutine run_variant_checks(x_in, pair_out, mut_out, rec_arr_out)
    real(wp), intent(in) :: x_in
    real(wp), intent(out) :: pair_out(2)
    real(wp), intent(out) :: mut_out
    real(wp), allocatable, intent(out) :: rec_arr_out(:)

    pair_out = make_pair(x_in)
    mut_out = ping(3, x_in)
    rec_arr_out = rec_vec(2, x_in)

  contains

    pure function make_pair(x) result(v)
      real(wp), intent(in) :: x
      real(wp) :: v(2)
      v(1) = x
      v(2) = -x
    end function make_pair

    recursive function ping(k, x) result(res)
      integer, intent(in) :: k
      real(wp), intent(in) :: x
      real(wp) :: res
      if (k <= 0) then
        res = 0.0_wp
      else
        res = x + pong(k - 1, x)
      end if
    end function ping

    recursive function pong(k, x) result(res)
      integer, intent(in) :: k
      real(wp), intent(in) :: x
      real(wp) :: res
      if (k <= 0) then
        res = 0.0_wp
      else
        res = x + ping(k - 1, x)
      end if
    end function pong

    recursive function rec_vec(k, x) result(a)
      integer, intent(in) :: k
      real(wp), intent(in) :: x
      real(wp), allocatable :: a(:)
      real(wp), allocatable :: sub(:)
      if (k <= 1) then
        allocate(a(1))
        a(1) = x
      else
        sub = rec_vec(k - 1, x)
        allocate(a(k))
        a(1:k-1) = sub
        a(k) = real(k, wp) * x
      end if
    end function rec_vec

  end subroutine run_variant_checks

end module gap_ck_ifrv_sub_m

program gap_cond_kind_internal_func_return_variant
  use gap_ck_ifrv_kinds_m
  use gap_ck_ifrv_sub_m
  implicit none
  real(wp) :: x_val, pair_val(2), mut_val, prog_val, expected_x
  real(wp), allocatable :: rec_arr(:)
  logical :: ok_pair, ok_mut, ok_rec_arr, ok_prog

  expected_x = 1.0_wp + 1.0e-12_wp
  x_val = expected_x

  call run_variant_checks(x_val, pair_val, mut_val, rec_arr)
  prog_val = prog_scale(x_val)

  ok_pair = abs(pair_val(1) - expected_x) < 1.0e-14_wp .and. &
            abs(pair_val(2) + expected_x) < 1.0e-14_wp
  ok_mut = abs(mut_val - 3.0_wp * expected_x) < 1.0e-14_wp
  ok_rec_arr = allocated(rec_arr) .and. size(rec_arr) == 2
  if (ok_rec_arr) then
    ok_rec_arr = abs(rec_arr(1) - expected_x) < 1.0e-14_wp .and. &
                 abs(rec_arr(2) - 2.0_wp * expected_x) < 1.0e-14_wp
  end if
  ok_prog = abs(prog_val - (2.0_wp * expected_x)) < 1.0e-14_wp

  if (ok_pair .and. ok_mut .and. ok_rec_arr .and. ok_prog) then
    print *, 'PASS'
  else
    print *, 'FAIL', ok_pair, ok_mut, ok_rec_arr, ok_prog, pair_val, mut_val, prog_val
    stop 1
  end if

contains

  pure function prog_scale(x) result(y)
    real(wp), intent(in) :: x
    real(wp) :: y
    y = 2.0_wp * x
  end function prog_scale

end program gap_cond_kind_internal_func_return_variant
