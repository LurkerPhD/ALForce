      program main
          INTEGER ptrs(2)
          pointer (ptr, a(50))
          pointer (ptr, b(50))
          pointer (ptr1, c(50))
          pointer (ptr1, d(50))
          EQUIVALENCE(ptrs(1),ptr)
          EQUIVALENCE(ptrs(2),ptr1)
          data ptrs / -1 /
          
          print *, '修改ptrs前：', loc(a)
      
          call sp(ptrs)
      
          print *, '修改ptrs后：', loc(a)

          ptr = 0

          print *, '修改ptr前：', loc(a)
      
          call sp(ptr)
      
          print *, '修改ptr后：', loc(a)
          

      end

      subroutine sp(p)
        p = 1234
      end

    !   当EQUIVALENCE多个时，只对b调用了set_ptr
    !   在对转换指针类型变量时应对指针取地址，sp(ptr) 转换后应为 SP(&(ptr));