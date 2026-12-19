module gap_fstring_dyn_concat_mod
   implicit none
contains
   function make_left(n) result(res)
      integer, intent(in) :: n
      character(len=:), allocatable :: res
      res = repeat("a", n) // "|"
   end function make_left

   function make_right(n) result(res)
      integer, intent(in) :: n
      character(len=:), allocatable :: res
      res = repeat("b", n)
   end function make_right
end module gap_fstring_dyn_concat_mod

program gap_fstring_dyn_concat
   use gap_fstring_dyn_concat_mod
   implicit none
   character(len=:), allocatable :: s

   s = make_left(2) // make_right(3)
   print *, len(s), ":", s
   if (s /= "aa|bbb") error stop 1

   s = make_left(0) // make_right(2)
   print *, len(s), ":", s
   if (s /= "|bb") error stop 2

   print *, "PASS"
end program gap_fstring_dyn_concat
