program gap_f_read_blank_field
  implicit none
  character(len=8) :: jcardi
  real(8)          :: r8inp
  integer          :: iochk

  ! Pattern from MYSTRAN SUBROUTINE R8FLD:
  !   READ(JCARDI,'(F16.0)',IOSTAT=IOCHK) R8INP
  ! with JCARDI an all-blank 8-char field.
  ! gfortran: an all-blank field reads as 0.0 with iostat=0
  ! (blanks in an F-format input field are treated as zeros).
  jcardi = '        '
  r8inp  = -999.0d0
  read(jcardi,'(F16.0)',iostat=iochk) r8inp
  write(*,'(A,I0)') 'IOSTAT=', iochk
  if (iochk == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  endif
end program gap_f_read_blank_field
