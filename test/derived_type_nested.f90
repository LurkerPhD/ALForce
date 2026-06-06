! Nested derived types
module nested_mod
  implicit none

  type :: address
    integer :: number
    character(len=20) :: street
    character(len=10) :: city
  end type address

  type :: person
    character(len=20) :: name
    integer :: age
    type(address) :: addr     ! nested type
  end type person

  type :: inner
    real :: value
  end type inner

  type :: outer
    integer :: id
    type(inner) :: in        ! nested
    type(inner) :: items(3)  ! array of nested type
  end type outer

contains

  subroutine print_person(p)
    type(person), intent(in) :: p
    write(6, '(a)') trim(p%name)
    write(6, '(i3)') p%age
    write(6, '(i4, 1x, a)') p%addr%number, trim(p%addr%street)
  end subroutine print_person

end module nested_mod

program test_nested_type
  use nested_mod
  implicit none

  type(person) :: p
  type(outer) :: o

  p%name = 'Alice'
  p%age = 30
  p%addr%number = 123
  p%addr%street = 'Main St'
  p%addr%city = 'NYC'

  call print_person(p)

  o%id = 1
  o%in%value = 3.14
  o%items(1)%value = 1.0
  o%items(2)%value = 2.0
  o%items(3)%value = 3.0

  write(6, '(i3, f5.2)') o%id, o%in%value
  write(6, '(3f5.1)') o%items(1:3)%value
end program test_nested_type
