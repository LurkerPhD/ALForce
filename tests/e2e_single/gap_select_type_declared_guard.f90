! A SELECT TYPE whose guards are decided by the DECLARED type of the
! selector (F2018 11.1.3): inside a branch the associate name's declared
! type is the guard's, and for a selector whose declared type already IS the
! guard's type the matching branch is the one written.
module m
  implicit none
  type :: base
     integer :: i
  end type base
  type, extends(base) :: child
     integer :: j
  end type child
contains
  subroutine show(x)
    class(child), intent(in) :: x
    select type (y => x)
    type is (child)
       print *, 'child', y%i, y%j
    class default
       print *, 'never'
    end select
  end subroutine show
end module m

program select_type_declared_guard
  use m
  implicit none
  type(child) :: c
  c%i = 1
  c%j = 2
  call show(c)
end program select_type_declared_guard
