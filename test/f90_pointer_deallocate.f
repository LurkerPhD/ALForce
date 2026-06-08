      program pointer_deallocate
      implicit none
      real, pointer :: p(:)

      allocate(p(4))
      p = (/10.0, 20.0, 30.0, 40.0/)

      print *, "Allocated array:", p

      deallocate(p)
      nullify(p)
      print *, "After deallocate + nullify, associated(p) =",
     + associated(p)
      end program pointer_deallocate
