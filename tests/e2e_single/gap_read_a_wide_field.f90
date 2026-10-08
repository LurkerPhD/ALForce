program gap_read_a_wide_field
  ! An A edit descriptor whose width comes from the RUNTIME format, wider
  ! than the runtime's fixed field buffer.
  ! Mirrors arpack-ng TESTS/mmio.f:
  !     READ (iunit,fmt=5) tmp1      with   5 FORMAT(1024A)
  ! into a CHARACTER*1024 TMP1.  read_builder::operator, built the field in
  ! a fixed char[256] and memset it to the runtime width, so a width > 256
  ! overran the stack buffer.
  ! Width used here: 1024 (the corpus's own width).
  implicit none
  character*1024 :: line
  character*8    :: head
  open(unit=7, file='gap_read_a_wide_field.tmp', status='unknown')
  write(7, '(A)') 'WIDE-FIELD-RECORD'
  rewind(7)
  read(7, '(1024A)') line
  close(7, status='delete')
  head = line(1:8)
  write(*, '(1H[,A,1H])') head
  write(*, '(1HL,I4)') len_trim(line)
end program
