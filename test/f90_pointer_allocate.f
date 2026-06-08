      program pointer_deallocate
      implicit none
      real, pointer :: p(:)
      integer :: i

      ! 分配内存
      allocate(p(5))
      p = (/1,2,3,4,5/)

      print *, "Before deallocate:"
      print *, " associated(p) =", associated(p)
      print *, " p =", p

      ! 释放内存
      deallocate(p)

      print *, "After deallocate:"
      print *, " associated(p) =", associated(p)
      if (.not. associated(p)) then
            print *, "p is now disassociated (invalid)"
      end if

      ! ⚠️ 注意：此时不能再访问 p(i)，否则运行时错误
      end program pointer_deallocate