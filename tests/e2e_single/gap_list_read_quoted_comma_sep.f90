! ------------------------------------------------------------------------
! Provenance: openfast modules/nwtc-library/src/NWTC_IO.f90 (ParseChAry)
!   Triggered by hd_NBodyMod3 reading NBodyMod3.dat line 18:
!     "semi_center", "semi_col1", "semi_col2", "semi_col3"    PotFile ...
! Root cause: src/alforce/runtime/io.h read_list_token() returns immediately
!   after reading a quoted string without consuming its trailing value
!   separator (optional blanks + `,` / `;`). The next read_list_token()
!   call then sees the `,` in value position and treats it as a NULL value,
!   leaving every second array element untouched (blank).
! ------------------------------------------------------------------------
program gap_list_read_quoted_comma_sep
  implicit none
  character(len=20) :: ary(4)
  character(len=20) :: s3(3)
  character(len=128) :: line
  integer :: ios

  ary = ''
  line = '"semi_center", "semi_col1", "semi_col2", "semi_col3"    PotFile'
  call parse_ch_ary(line, ary, 4, ios)
  print '(A,I0)', 'ios1=', ios
  print '(4(A,1X))', trim(ary(1)), trim(ary(2)), trim(ary(3)), trim(ary(4))

  s3 = 'init'
  line = '''alpha'' , ''beta'' , ''gamma'''
  read (line, *, iostat=ios) s3
  print '(A,I0)', 'ios2=', ios
  print '(3(A,1X))', trim(s3(1)), trim(s3(2)), trim(s3(3))

  s3 = 'keep'
  line = '"first",, "third"'
  read (line, *, iostat=ios) s3
  print '(A,I0)', 'ios3=', ios
  print '(3(A,1X))', trim(s3(1)), trim(s3(2)), trim(s3(3))

contains

  subroutine parse_ch_ary(buf, out_ary, n, err)
    character(*), intent(in)  :: buf
    integer,      intent(in)  :: n
    character(*), intent(out) :: out_ary(n)
    integer,      intent(out) :: err
    out_ary = ''
    read (buf, *, iostat=err) out_ary
  end subroutine parse_ch_ary

end program gap_list_read_quoted_comma_sep
