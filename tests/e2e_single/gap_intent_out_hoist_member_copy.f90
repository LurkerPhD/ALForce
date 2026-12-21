module m_hoist_member
  implicit none

  type :: err_t
    integer :: code = 0
    character(len=:), allocatable :: message
  end type err_t

  type :: part_t
    integer :: part = 0
    integer :: nparts = 1
  end type part_t

  type :: holder_t
    type(part_t) :: p
  end type holder_t

contains

  subroutine set_part(err, p, new_part, new_nparts)
    type(err_t), allocatable, intent(out) :: err
    type(part_t), intent(out) :: p
    integer, intent(in) :: new_part, new_nparts
    p%part = new_part
    p%nparts = new_nparts
  end subroutine set_part

  subroutine caller(err, h)
    type(err_t), allocatable, intent(out) :: err
    type(holder_t), intent(inout) :: h
    call set_part(err, h%p, 3, 4)
  end subroutine caller

end module m_hoist_member

program gap_intent_out_hoist_member_copy
  use m_hoist_member
  implicit none
  type(err_t), allocatable :: err
  type(holder_t) :: h

  call caller(err, h)
  print *, "part=", h%p%part, "nparts=", h%p%nparts
  if (h%p%part /= 3 .or. h%p%nparts /= 4) then
    stop 1
  end if
end program gap_intent_out_hoist_member_copy
