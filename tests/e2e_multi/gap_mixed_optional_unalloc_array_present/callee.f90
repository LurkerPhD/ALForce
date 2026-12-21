module m_callee
   implicit none
   private
   public :: check_opt
contains
   subroutine check_opt(a, flag)
      real(8), intent(in), optional :: a(:)
      integer, intent(out) :: flag
      if (present(a)) then
         flag = 1
      else
         flag = 0
      end if
   end subroutine check_opt
end module m_callee
