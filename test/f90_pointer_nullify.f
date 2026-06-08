      program pointer_nullify
      implicit none
      real, target   :: a(3)
      real, pointer  :: p(:)

      a = (/1.0, 2.0, 3.0/)
      ! 让指针 p 指向数组 a
      p => a

      print *, "Before nullify:"
      print *, " associated(p) =", associated(p)
      print *, " p(1) =", p(1)   ! 可以正常访问数据

      ! 断开关联
      nullify(p)

      print *, "After nullify:"
      print *, " associated(p) =", associated(p)
      if (.not. associated(p)) then
            print *, "p is now disassociated (no target)"
      end if

      end program pointer_nullify
