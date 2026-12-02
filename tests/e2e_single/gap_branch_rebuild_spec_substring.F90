program gap_branch_rebuild_spec_substring
  implicit none
  integer :: n, m
  character(len=*) :: banner
#ifdef USE_ALT
  parameter (n = 5, m = n + 2)
#else
  parameter (n = 4, m = n + 2)
#endif
  parameter (banner = '  alpha beta  ')
  character(len=*), parameter :: p_sub = banner(3:7)
  character(len=*), parameter :: p_adjl = adjustl(banner)
  character(len=*), parameter :: p_adjr = adjustr(banner)
  integer, parameter :: p_idx = index(banner, 'beta')
  integer, parameter :: p_idx_b = index(banner, 'a', .true.)
  integer, parameter :: p_sc = scan(banner, 'tb', back=.true.)
  integer, parameter :: p_vf = verify('aaab', 'a')
  character(len=10) :: s, t, u
  character(len=14) :: dyn_adj
  integer :: i1, i3, i4
  integer(8) :: i2
  integer :: lo, hi

#ifdef USE_ALT
  if (n /= 5 .or. m /= 7) stop 1
#else
  if (n /= 4 .or. m /= 6) stop 1
#endif
  if (p_sub /= 'alpha') stop 2
  if (len(p_adjl) /= 14 .or. p_adjl /= 'alpha beta    ') stop 3
  if (len(p_adjr) /= 14 .or. p_adjr /= '    alpha beta') stop 4
  if (p_idx /= 9 .or. p_idx_b /= 12) stop 5
  if (p_sc /= 11 .or. p_vf /= 4) stop 6

  s = 'abcdefghij'
  lo = 2
  hi = n
  s(lo:hi) = 'XYZ'
#ifdef USE_ALT
  if (s /= 'aXYZ fghij') stop 7
#else
  if (s /= 'aXYZefghij') stop 7
#endif

  s = 'abcdefghij'
  s(:2) = 'AB'
  s(8:) = '!'
  if (s /= 'ABcdefg!  ') stop 8

  t = s(2:5)
  if (t /= 'Bcde    ') stop 9
  t = s(:3)
  if (t /= 'ABc     ') stop 10
  u = s(4:)
  if (u /= 'defg!     ') stop 11
  t = s(:)
  if (t /= 'ABcdefg!  ') stop 12
  t = 'abcdef'(2:4)
  if (t /= 'bcd     ') stop 13

  s(:) = '0123453489'
  i1 = index(s, '34')
  i2 = index(s, '34', .true., kind=8)
  i3 = scan(s, '84', back=.true.)
  i4 = verify(s, '0123')
  if (i1 /= 4 .or. i2 /= 7_8 .or. i3 /= 9 .or. i4 /= 5) stop 14

  dyn_adj = adjustl('  ' // s(1:10))
  if (dyn_adj(1:12) /= '0123453489  ') stop 15
  dyn_adj = adjustr('  0123  ') // 'xxxxxx'
  if (dyn_adj(1:8) /= '    0123') stop 16

  if (m < 0) then
    pause
    pause 7
    pause 'hold'
  end if

  print *, n, m, p_sub, i1
  print *, i2, i3, i4
  print *, trim(s), ' | ', trim(dyn_adj)
end program gap_branch_rebuild_spec_substring
