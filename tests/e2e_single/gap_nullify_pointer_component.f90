! NULLIFY accepts a pointer DESIGNATOR, not only an identifier: `nullify(h%q)`
! clears a pointer COMPONENT (F2018 10.2.3.1, `nullify(pointer-object-list)`).
! The parser here only took an identifier name, so `%` made it expect ')' and
! fail — taking the whole unit (and every binding declared in it) with it.
module gap_nullify_mod
  implicit none
  type :: holder_t
    integer, pointer :: q => null()
  end type holder_t
  type :: box_t
    type(holder_t) :: h
  contains
    procedure :: clear => box_clear
  end type box_t
contains
  subroutine box_clear(self)
    class(box_t), intent(inout) :: self
    nullify(self%h%q)
  end subroutine box_clear
end module gap_nullify_mod

program gap_nullify_pointer_component
  use gap_nullify_mod
  implicit none
  type(box_t) :: b
  nullify(b%h%q)
  call b%clear()
  print '(A)', 'nullify ok'
end program gap_nullify_pointer_component
