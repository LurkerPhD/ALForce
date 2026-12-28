! INDEX with a character literal haystack and a substring needle of a fixed-length
! character variable: `INDEX("-_", s(1:1))`.
! Lowering emits `f2c::index<f2c_i4>("-_", s({1, 1}))`, where arg 1 is `const char [3]`
! and arg 2 is `f2c::substr_proxy<f2c::fstring<20>>`, which matches no overload in
! `runtime/fortran_string.h` (`substr_proxy` is excluded from `_is_index_operand_v`,
! and named `substr_proxy` needle overloads only exist for `fstring<N>` and `fstring_view`).
! Reproduces openfast InflowWind_Subs baseline BUILD_FAIL.
program gap_index_literal_substr_needle
  implicit none
  character(len=20) :: s
  integer :: p1, p2, p3, p4, p5, p6

  s = '-Wind'
  p1 = index('-_', s(1:1))
  s = '_Wind'
  p2 = index('-_', s(1:1))
  s = 'MWind'
  p3 = index('mM', s(1:1))
  s = 'Wind'
  p4 = index('-_', s(1:1))
  s = 'xbcx'
  p5 = index('abcbc', s(2:3))
  p6 = index('abcbc', s(2:3), back=.true.)

  print '(6(I0,1X))', p1, p2, p3, p4, p5, p6
  if (p1 == 1 .and. p2 == 2 .and. p3 == 2 .and. p4 == 0 .and. p5 == 2 .and. p6 == 4) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_index_literal_substr_needle
