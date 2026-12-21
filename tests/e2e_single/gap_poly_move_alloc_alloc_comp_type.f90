program test_poly_move_alloc_alloc_comp_type
   implicit none

   type :: item_t
      integer :: val = 0
      class(*), allocatable :: raw
   end type item_t

   type :: list_t
      type(item_t), allocatable :: list(:)
   end type list_t

   type(item_t) :: cache
   type(list_t), allocatable :: tmp

   allocate(tmp)
   allocate(tmp%list(2))
   tmp%list(1)%val = 11
   tmp%list(2)%val = 22

   call move_alloc(tmp, cache%raw)

   if (allocated(tmp)) stop 1
   if (.not. allocated(cache%raw)) stop 2

   select type (p => cache%raw)
   type is (list_t)
      if (.not. allocated(p%list)) stop 3
      if (size(p%list) /= 2) stop 4
      if (p%list(1)%val /= 11 .or. p%list(2)%val /= 22) stop 5
      write(*, '(2I5)') p%list(1)%val, p%list(2)%val
   class default
      stop 6
   end select
   write(*, '(A)') 'PASS'
end program test_poly_move_alloc_alloc_comp_type
