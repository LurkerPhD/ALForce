program branch_rebuild_intrinsic_types
#ifdef USE_WIDE
  implicit double precision (a-b, d-h, o-z), integer(8) (i-n)
#else
  implicit real(4) (a-b, d-h, o-z), integer(4) (i-n)
#endif
  implicit character*4 (c)

#ifdef ALT_TEXT
  character(len=*), parameter :: label_tag = 'ALT' // '_1'
#else
  character(len=*), parameter :: label_tag = repeat('X', 3) // '0'
#endif
  integer, parameter :: tag_len = len(label_tag)
  integer, parameter :: ik8 = selected_int_kind(12)
  integer, parameter :: rk8 = selected_real_kind(15, 307)
  integer, parameter :: qk = kind(1.0d0)

  character(len=tag_len) :: s_exact
  character*8 :: s_wide
  character :: s_short*3, ch1
  complex :: z_single
  complex(rk8) :: z_double
  double complex :: z_sum

  ival = int(3.7d0, kind=kind(0_8)) + ik8
  aval = 2.5d0
  cval = 'abcd'

  s_exact = label_tag
  s_wide = s_exact // '!'
  s_short = 'ok '
  ch1 = 'B'

  select case (ch1)
  case ('A':'C')
    s_short = 'AC '
  case default
    s_short = 'OT '
  end select

  z_single = (1.5, -2.0)
  z_double = cmplx(2.0d0, 3.5d0, kind=rk8)
  z_sum = z_single + z_double - conjg(z_single)

  write(*, '(A,1X,A,1X,A,1X,A,1X,I6)') s_exact, s_wide, s_short, cval, ival
  write(*, '(F6.2,1X,F6.2,1X,F6.2,1X,2I4)') aval, real(z_sum), aimag(z_sum), qk, tag_len
  print *, len_trim(s_short), ichar('A'), achar(66)
end program branch_rebuild_intrinsic_types
