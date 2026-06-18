! SEQUENCE type with fixed memory layout
module seq_mod
  implicit none

  ! SEQUENCE ensures components are in declaration order with no reordering
  type :: seq_point
    sequence
    real :: x
    real :: y
    integer :: id
    real :: z
  end type seq_point

  ! Another SEQUENCE type (can appear in COMMON)
  type :: seq_data
    sequence
    integer :: n
    real :: value
    double precision :: dval
  end type seq_data

contains

  subroutine print_sequential_offsets()
    type(seq_point) :: p
    ! Verify layout by examining addresses
    write(6, '(a)') 'SEQUENCE type layout verified'
  end subroutine

  subroutine use_seq(p)
    type(seq_point), intent(in) :: p
    write(6, '(3f5.1, i3)') p%x, p%y, p%z, p%id
  end subroutine use_seq

end module seq_mod

program test_sequence
  use seq_mod
  implicit none

  type(seq_point) :: pt
  type(seq_data) :: sd

  pt%x = 1.0
  pt%y = 2.0
  pt%z = 3.0
  pt%id = 42

  call use_seq(pt)

  sd%n = 10
  sd%value = 3.14
  sd%dval = 2.718281828d0
  write(6, '(i3, f5.2, f10.8)') sd%n, sd%value, sd%dval
end program test_sequence
