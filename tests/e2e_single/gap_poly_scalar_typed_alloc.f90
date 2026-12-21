program gap_poly_scalar_typed_alloc
   implicit none
   class(*), allocatable :: h

   allocate(integer :: h)
   if (.not. allocated(h)) stop 1

   select type (h)
   type is (integer)
      h = 42
      write(*, '(A,1X,I0)') 'INT', h
   class default
      stop 2
   end select

   deallocate(h)
   if (allocated(h)) stop 3
   write(*, '(A)') 'OK'
end program gap_poly_scalar_typed_alloc
