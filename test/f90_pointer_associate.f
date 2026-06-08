      program pointer_associate
      implicit none
      real, pointer :: p(:)
      real, target  :: a(5)
      real, pointer :: p1

      a = (/1.0, 2.0, 3.0, 4.0, 5.0/)
      p => a   ! 让指针指向数组 a

      print *, "p="
      print *, p
      p => a(3:)   ! 让指针指向数组 a

      print *, "p="
      print *, p(2:3)

      p(3) = 99.0
      print *, "After p(3)=99, a = ", a

      p1=>a(2)
      print *, "p1=", p1
      end program pointer_associate
