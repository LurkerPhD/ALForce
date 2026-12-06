program f2018_c_loc_sequence_storage
  use iso_c_binding, only: c_ptr, c_loc, c_f_pointer, c_associated
  implicit none

  type :: seq_pair
    sequence
    integer :: a
    integer :: b
  end type seq_pair

  type(seq_pair), target :: rec
  type(c_ptr) :: cp
  integer, pointer :: p_a

  rec%a = 10
  rec%b = 20
  cp = c_loc(rec%a)
  if (.not. c_associated(cp)) stop 1
  call c_f_pointer(cp, p_a)
  p_a = 99
  if (rec%a /= 99) stop 2
  if (rec%b /= 20) stop 3
  print *, "PASS", rec%a, rec%b
end program f2018_c_loc_sequence_storage
