! gap_index_trailing_blank_needle.f90
! Issue #30: legacy named f2c::index overloads in runtime/fortran_string.h
! trimmed trailing blanks on fstring<N> needles (sub.len_trim() instead of N),
! ignored BACK=.TRUE. on empty needles (returning 1 instead of LEN(STRING)+1),
! and hardcoded f2c_i4 casts instead of template result kind R.
! F2018 16.9.100: INDEX searches for the full declared extent of SUBSTRING
! (trailing blanks are significant) and returns LEN(STRING)+1 when LEN(SUBSTRING)==0
! and BACK is .TRUE.
module m_gap_index_30
  implicit none
contains
  subroutine check_view_and_dyn(s, k, r1, r2, r3, r4, r5)
    character(len=*), intent(in) :: s
    integer, intent(in) :: k
    integer, intent(out) :: r1, r2, r3, r4
    integer(8), intent(out) :: r5
    character(len=3) :: n_trail, n_blank
    character(len=k) :: dyn_s

    n_trail = 'b  '
    n_blank = '   '
    dyn_s = s

    ! fstring_view + fstring<N> needle with trailing blanks
    r1 = index(s, n_trail)
    ! fstring_view + all-blank fstring<N> needle
    r2 = index(s, n_blank)
    ! fstring_dyn + fstring<N> needle with trailing blanks
    r3 = index(dyn_s, n_trail)
    ! fstring_view + empty needle with back=.true.
    r4 = index(s, '', back=.true.)
    ! explicit kind=8 result
    r5 = index(s, 'b', back=.true., kind=8)
  end subroutine
end module

program gap_index_trailing_blank_needle
  use m_gap_index_30
  implicit none
  character(len=3) :: h3, n3, b3
  character(len=5) :: h5
  integer :: p1, p2, p3, p4, p5, p6, p7, p8
  integer(8) :: p9, p10

  h3 = 'ab '
  n3 = 'b  '
  b3 = '   '
  h5 = 'ab cd'

  ! fstring<N> + fstring<N> with trailing blanks (must NOT trim needle)
  p1 = index(h3, n3)
  p2 = index(h3, b3)
  ! fstring<N> + empty literal with back=.true. (must be LEN(h5)+1 = 6)
  p3 = index(h5, '', back=.true.)
  ! trim(h5) (std::string) + fstring<N> needle with trailing blanks
  p4 = index(trim(h5), n3)
  ! explicit kind=8 on fstring<N> + literal
  p9 = index(h5, 'd', kind=8)

  call check_view_and_dyn('ab ', 3, p5, p6, p7, p8, p10)

  write(*, '(10(I0,1X))') p1, p2, p3, p4, p5, p6, p7, p8, p9, p10
  if (p1 /= 0) stop 1
  if (p2 /= 0) stop 2
  if (p3 /= 6) stop 3
  if (p4 /= 0) stop 4
  if (p5 /= 0) stop 5
  if (p6 /= 0) stop 6
  if (p7 /= 0) stop 7
  if (p8 /= 4) stop 8
  if (p9 /= 5_8) stop 9
  if (p10 /= 2_8) stop 10
  write(*, '(A)') 'PASS'
end program gap_index_trailing_blank_needle
