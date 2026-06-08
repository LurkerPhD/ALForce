      program pointer_slice
      implicit none
      real, pointer :: p(:)
      real, target  :: a(6)
      a = (/1, 2, 3, 4, 5, 6/)
      p => a(2:5)   ! 指向数组的一个切片

      print *, "p points to a(2:5):"
      print *, p

      p(1) = 99.0
      print *, "After modifying p(1), a = ", a
      end program pointer_slice
