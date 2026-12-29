! test_m3_string_matrix.f90
! W2-M3 / W5-A end-to-end Fortran string protocol orthogonal matrix.
! Exercises fixed-length, assumed-length (fstring_view), automatic-length
! (fstring_dyn), deferred-length allocatable (fortran_char), substrings
! (substr_proxy), COMMON character variables, character scalar pointers,
! temporary concatenations, embedded NULs (ACHAR(0)), and trailing blanks
! across INDEX, SCAN, VERIFY, LEN_TRIM, TRIM, ADJUSTL, ADJUSTR, ICHAR,
! REPEAT, relational operators, and LGE/LGT/LLE/LLT.
module m_m3_string_matrix
  implicit none
contains
  subroutine run_dummy_checks(s, n)
    character(len=*), intent(in) :: s
    integer, intent(in) :: n
    character(len=n) :: dyn
    character(len=:), allocatable :: def
    character(len=3) :: nul3
    character(len=4) :: rep2

    dyn = s
    def = s
    nul3 = 'a' // achar(0) // 'b'

    if (len_trim(s) /= 3) stop 101
    if (len_trim(dyn) /= 3) stop 102
    if (len_trim(def) /= 3) stop 103
    if (len_trim(s(1:3)) /= 3) stop 104
    if (len_trim(trim(s)) /= 3) stop 105

    if (s /= nul3) stop 106
    if (dyn /= nul3) stop 107
    if (def /= nul3) stop 108
    if (.not. lge(s, nul3)) stop 109
    if (.not. lle(dyn, nul3)) stop 110
    if (.not. llt(def, 'a' // achar(0) // 'c')) stop 111
    if (.not. lgt('a' // achar(0) // 'c', s)) stop 112

    if (index(s, achar(0)) /= 2) stop 113
    if (index(dyn, achar(0) // 'b') /= 2) stop 114
    if (index(def, '', back=.true.) /= 6) stop 115
    if (index(s, 'b  ') /= 3) stop 116
    if (index(s, 'b   ') /= 0) stop 130
    if (index(s(1:3), achar(0), back=.true., kind=8) /= 2_8) stop 117

    if (scan(s, achar(0)) /= 2) stop 118
    if (scan(dyn, ' ', back=.true.) /= 5) stop 119
    if (verify(def, 'a' // achar(0) // 'b') /= 4) stop 120
    if (verify(s, '', back=.true.) /= 5) stop 121

    if (ichar(s(2:2)) /= 0) stop 122
    if (ichar(dyn(3:3), kind=8) /= ichar('b', kind=8)) stop 123
    if (len(repeat(s(1:2), 3)) /= 6) stop 124
    rep2 = repeat(s(1:2), 2)
    if (ichar(rep2(4:4)) /= 0) stop 125

    if (adjustl('  ' // s(1:3)) /= s) stop 126
    if (adjustr(s) /= '  ' // nul3) stop 127
    if (adjustr(dyn) /= '  ' // nul3) stop 128
    if (adjustr(def) /= '  ' // nul3) stop 129
  end subroutine
end module

program test_m3_string_matrix
  use m_m3_string_matrix
  implicit none
  character(len=5) :: c_comm
  common /m3strblk/ c_comm
  character(len=5), target :: tgt
  character(len=5), pointer :: ptr
  character(len=5) :: s5
  character(len=3) :: s3
  character(len=6) :: cat6

  s5 = 'a' // achar(0) // 'b  '
  s3 = 'a' // achar(0) // 'b'
  c_comm = s5
  tgt = s5
  ptr => tgt

  ! Fixed-length, COMMON, and pointer checks with embedded NUL + trailing blanks
  if (s5 /= s3) stop 1
  if (c_comm /= s3) stop 2
  if (ptr /= s3) stop 3
  if (s5 >= 'a' // achar(0) // 'c') stop 4
  if (index(s5, s3) /= 1) stop 5
  if (index(c_comm, achar(0) // 'b') /= 2) stop 6
  if (index(ptr, achar(0) // 'b') /= 2) stop 7
  if (index(s5, '', back=.true.) /= 6) stop 8
  if (len_trim(c_comm) /= 3) stop 9
  if (len_trim(ptr) /= 3) stop 10
  if (len(trim(c_comm)) /= 3) stop 11
  if (len(trim(ptr)) /= 3) stop 12
  if (ichar(c_comm(2:2)) /= 0) stop 13
  if (ichar(ptr(2:2)) /= 0) stop 14
  if (adjustr(c_comm) /= '  ' // s3) stop 15
  if (adjustl('  ' // s3) /= s5) stop 16
  if (len(s3 // 'x' // achar(0) // 'y') /= 6) stop 17
  cat6 = s3 // 'x' // achar(0) // 'y'
  if (ichar(cat6(5:5)) /= 0) stop 18

  call run_dummy_checks(s5, 5)

  write(*, '(A)') 'M3_STRING_PASS'
end program test_m3_string_matrix
