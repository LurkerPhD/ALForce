! Converted C++ operations invoked by native Fortran driver.f90.
subroutine cpp_read_line(u, line, ios)
  implicit none
  integer, intent(in) :: u
  character(len=*), intent(out) :: line
  integer, intent(out) :: ios
  line = ''
  read(u, '(A)', iostat=ios) line
end subroutine cpp_read_line

subroutine cpp_close_unit_del(u, ios)
  implicit none
  integer, intent(in) :: u
  integer, intent(out) :: ios
  close(u, status='DELETE', iostat=ios)
end subroutine cpp_close_unit_del

subroutine cpp_write_keep_then_dup_del(u, fname, ios1, ios2)
  implicit none
  integer, intent(in) :: u
  character(len=*), intent(in) :: fname
  integer, intent(out) :: ios1, ios2
  open(unit=u, file=trim(fname), access='SEQUENTIAL', form='FORMATTED', status='REPLACE')
  write(u, '(A)') 'KEPT_OK'
  close(u, status='KEEP', iostat=ios1)
  close(u, status='DELETE', iostat=ios2)
end subroutine cpp_write_keep_then_dup_del

subroutine cpp_backspace_unit(u, ios)
  implicit none
  integer, intent(in) :: u
  integer, intent(out) :: ios
  backspace(u, iostat=ios)
end subroutine cpp_backspace_unit

subroutine cpp_open_rw_unit(u, fname)
  implicit none
  integer, intent(in) :: u
  character(len=*), intent(in) :: fname
  open(unit=u, file=trim(fname), access='SEQUENTIAL', form='FORMATTED', status='REPLACE')
end subroutine cpp_open_rw_unit

subroutine cpp_write_int(u, val)
  implicit none
  integer, intent(in) :: u, val
  write(u, '(I0)') val
end subroutine cpp_write_int

subroutine cpp_rewind_unit(u, ios)
  implicit none
  integer, intent(in) :: u
  integer, intent(out) :: ios
  rewind(u, iostat=ios)
end subroutine cpp_rewind_unit

subroutine cpp_read_int(u, val, ios)
  implicit none
  integer, intent(in) :: u
  integer, intent(out) :: val, ios
  val = -1
  read(u, *, iostat=ios) val
end subroutine cpp_read_int
