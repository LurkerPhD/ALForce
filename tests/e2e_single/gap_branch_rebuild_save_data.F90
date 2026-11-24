module branch_save_data_mod
  implicit none
#ifdef ALT_DATA
  integer, parameter :: REP_N = 3
#else
  integer, parameter :: REP_N = 2
#endif
  integer :: mod_tbl(4)
#ifdef ALT_DATA
  data mod_tbl(1:REP_N), mod_tbl(4) / REP_N * 20, 40 /
#else
  data mod_tbl(1:REP_N), mod_tbl(3:4) / REP_N * 20, 30, 40 /
#endif
end module branch_save_data_mod

module branch_save_types_mod
  implicit none
  type :: pair_t
    integer :: a
    real :: b
  end type pair_t
  type :: wide_box_t
    real(8) :: wide(2)
  end type wide_box_t
  type :: narrow_box_t
    integer(4) :: narrow
  end type narrow_box_t
end module branch_save_types_mod

subroutine step_counters(out_g, out_attr, out_init, out_bare)
  implicit none
  integer, intent(out) :: out_g, out_attr, out_init, out_bare
#ifdef USE_SAVED
  integer, save :: g_cnt = 0
#else
  integer :: g_cnt
#endif
  integer, save :: attr_cnt = 10
  integer :: init_cnt = 100
  integer :: bare_cnt
  data bare_cnt / 500 /
#ifndef USE_SAVED
  g_cnt = 0
#endif

  g_cnt = g_cnt + 1
  attr_cnt = attr_cnt + 2
  init_cnt = init_cnt + 3
  bare_cnt = bare_cnt + 4
  out_g = g_cnt
  out_attr = attr_cnt
  out_init = init_cnt
  out_bare = bare_cnt
end subroutine step_counters

integer function bare_save_fn()
  implicit none
  integer :: acc
  integer :: tmp
  data acc / 0 /
  save
  tmp = 5
  acc = acc + tmp
  bare_save_fn = acc
end function bare_save_fn

program gap_branch_rebuild_save_data
  use branch_save_data_mod
  use branch_save_types_mod
  implicit none
  integer :: g1, a1, i1, b1, g2, a2, i2, b2
  integer :: bare_save_fn
  integer :: arr(5), mat(3, 3), i, j
  character(len=4) :: cs(2)
  type(pair_t) :: pt1, pt2
#ifdef ALT_DATA
  type(wide_box_t), save :: cbox
#else
  type(narrow_box_t), save :: cbox
#endif
  integer, save, target :: tgt = 77
  integer, pointer :: ptr

  data arr(2:4) / 7, 8, 9 /
  data arr(1), arr(5) / 1, 5 /
  data ((mat(i, j), i = 1, j), j = 1, 3) / 6 * 1 /
  data ((mat(i, j), i = j + 1, 3), j = 1, 2) / 3 * 2 /
  data cs(:)(1:2), cs(1)(3:4), cs(2)(3:4) / 'ab', 'cd', '12', '34' /
  data pt1%a, pt1%b, pt2 / 11, 2.5, pair_t(33, 4) /
#ifdef ALT_DATA
  data cbox%wide / 1.5d0, 2.5d0 /
#else
  data cbox%narrow / 99 /
#endif
  data ptr / tgt /

  call step_counters(g1, a1, i1, b1)
  call step_counters(g2, a2, i2, b2)
  print '(8(I0,1X))', g1, a1, i1, b1, g2, a2, i2, b2
  print '(I0,1X,I0)', bare_save_fn(), bare_save_fn()
  print '(4(I0,1X))', mod_tbl(1), mod_tbl(2), mod_tbl(3), mod_tbl(4)
  print '(5(I0,1X))', arr(1), arr(2), arr(3), arr(4), arr(5)
  print '(9(I0,1X))', mat
  print '(A,1X,A)', cs(1), cs(2)
  print '(I0,1X,F4.1,1X,I0,1X,F4.1)', pt1%a, pt1%b, pt2%a, pt2%b
#ifdef ALT_DATA
  print '(F4.1,1X,F4.1)', cbox%wide(1), cbox%wide(2)
#else
  print '(I0)', cbox%narrow
#endif
  print '(I0)', ptr
  print '(I0,1X,I0)', inner_saved(), inner_saved()
contains
  integer function inner_saved()
    integer, save :: k = 0
    k = k + 10
    inner_saved = k
  end function inner_saved
end program gap_branch_rebuild_save_data
