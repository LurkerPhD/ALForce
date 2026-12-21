module native_mod
   implicit none
   private
   public :: box

   character(len=5), target, save :: buf = "hello"

   type :: box
      integer :: tag = 1
   contains
      procedure :: get_string
   end type box

contains

   subroutine get_string(self, val)
      class(box), intent(in) :: self
      character(len=:), pointer, intent(out) :: val
      if (self%tag == 1) then
         val => buf
      else
         val => null()
      end if
   end subroutine get_string

end module native_mod
