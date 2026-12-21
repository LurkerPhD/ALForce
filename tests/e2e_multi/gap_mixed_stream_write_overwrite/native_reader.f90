module native_reader_mod
  implicit none
  private
  public :: read_first_byte
contains
  subroutine read_first_byte(filename, b)
    character(len=*), intent(in) :: filename
    integer, intent(out) :: b
    integer :: u
    character(len=1) :: c

    open(newunit=u, file=filename, form='unformatted', access='stream', status='old')
    read(u) c
    close(u, status='delete')
    b = ichar(c)
  end subroutine read_first_byte
end module native_reader_mod
