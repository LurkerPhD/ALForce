module m_math
   implicit none
   private
   public erfc
contains
   real function erfc(x)
      real, intent(in) :: x
      erfc = 2.0 * x
   end function erfc
end module m_math

program p
   use m_math
   implicit none
   real :: y
   y = 1.0 - erfc(3.0)
   if (abs(y - (-5.0)) > 1.0e-5) stop 1
   print '(F6.2)', y
end program p
