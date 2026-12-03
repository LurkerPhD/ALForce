subroutine sub_all(a, b, c, d, opt_s, s_fix, s_star, arr_p, arr_adj, arr_asz, arr_ash, dv)
  implicit none
#ifdef USE_ALT
  integer, parameter :: np = 4
  real(8), intent(inout) :: dv
#else
  integer, parameter :: np = 3
  real(4), intent(inout) :: dv
#endif
  integer, intent(in) :: a
  integer, value :: b
  integer, intent(inout), optional :: c
  integer :: d
  intent(out) :: d
  integer :: opt_s
  optional :: opt_s
  character(len=4), intent(in) :: s_fix
  character(len=*), intent(in) :: s_star
  integer, intent(inout) :: arr_p(0:np-1)
  integer, intent(in) :: arr_adj(a)
  integer, intent(in) :: arr_asz(2, *)
  integer, intent(in) :: arr_ash(:)

  b = b + 5
  if (a < 0) then
    d = -1
    return
  end if
  d = a + b + arr_adj(a) + arr_asz(2, 1) + size(arr_ash) + lbound(arr_ash, 1) + len(s_fix) + len(s_star)
  if (present(c)) then
    c = c + b
  end if
  if (present(opt_s)) then
    d = d + opt_s
  end if
  arr_p(np - 1) = arr_p(0) + d
  dv = dv * 2 + 1
end subroutine sub_all

subroutine sub_ash2(ash2, out_sum)
  implicit none
  integer, intent(inout) :: ash2(0:, 2:)
  integer, intent(out) :: out_sum
  ash2(0, 2) = ash2(0, 2) + 10
  out_sum = lbound(ash2, 1) + lbound(ash2, 2) + ubound(ash2, 1) + ubound(ash2, 2) + size(ash2)
end subroutine sub_ash2

subroutine sub_imp(k, x)
  k = k + 1
  x = x + 1.5
end subroutine sub_imp

pure subroutine sub_pure(x, y)
  implicit none
  integer, intent(in) :: x
  integer, intent(out) :: y
  y = x * 2
end subroutine sub_pure

subroutine sub_char_arr(sa, sb, tot)
  implicit none
  character(len=*), intent(in) :: sa(2)
  character(len=*), intent(in) :: sb(:)
  integer, intent(out) :: tot
  tot = len(sa) + len(sb) + size(sa) + size(sb)
end subroutine sub_char_arr

integer(8) function fn_prefix(x) result(res)
  implicit none
  integer(8), intent(in) :: x
  if (x == 0_8) then
    res = -1_8
    return
  end if
  res = x * 3_8 + 1_8
end function fn_prefix

function fn_body(a, b)
  implicit none
  integer :: fn_body
  integer, intent(in) :: a, b
  fn_body = a + b
end function fn_body

function fn_imp(k)
  fn_imp = k * 2 + 1
end function fn_imp

double precision function fn_dp(x)
  implicit none
  double precision, intent(in) :: x
  fn_dp = x * 2.5d0
end function fn_dp

double complex function fn_dc(z)
  implicit none
  double complex, intent(in) :: z
  fn_dc = z + (1.0d0, -2.0d0)
end function fn_dc

character(len=4) function cfn_fixed(s)
  implicit none
  character(len=*), intent(in) :: s
  cfn_fixed = s
end function cfn_fixed

character(len=*) function cfn_star(s) result(out_s)
  implicit none
  character(len=*), intent(in) :: s
  out_s = s
end function cfn_star

function afn_vec(n) result(out_v)
  implicit none
  integer, intent(in) :: n
  integer :: out_v(2)
  out_v = [n, n + 1]
end function afn_vec

function afn_lb(n) result(out_m)
  implicit none
  integer, intent(in) :: n
  integer :: out_m(0:1, 2)
  out_m = reshape([n, n + 1, n + 2, n + 3], [2, 2])
end function afn_lb

recursive integer function fn_rec(n) result(ans)
  implicit none
  integer, intent(in) :: n
  ans = n + 42
end function fn_rec

program gap_branch_rebuild_proc_def
  implicit none
#ifdef USE_ALT
  integer, parameter :: mode_val = 2
#else
  integer, parameter :: mode_val = 1
#endif
  integer :: vals(2)
  vals = [mode_val, mode_val * 10]
  print *, vals(1), vals(2)
end program gap_branch_rebuild_proc_def
