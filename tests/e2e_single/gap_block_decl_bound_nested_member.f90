program main
   implicit none
   type :: inner_t
      integer, allocatable :: arr(:, :)
   end type inner_t
   type :: outer_t
      type(inner_t) :: sub
   end type outer_t
   type(outer_t) :: obj
   allocate(obj%sub%arr(3, 2))
   block
      integer :: work(size(obj%sub%arr, 1))
      work = 1
      if (sum(work) /= 3) stop 1
   end block
   print *, "PASS"
end program main
