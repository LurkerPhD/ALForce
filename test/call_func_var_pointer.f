      program main
        implicit none
        integer tar
        pointer(p, tar)

        integer my_var
        data my_var / 0 /

        p = loc(my_var)
        call modify_ptr(p)
        print *, tar
      end

      subroutine modify_ptr(p_in)
        implicit none

        integer tar_local
        pointer (p_in, tar_local)

        tar_local = 999
      end

      ! cary指针作为参数传递时，需传递地址
      ! 现在转换后是 modify_ptr(p) ，应该转换为 modify_ptr(&(p))