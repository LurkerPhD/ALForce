      program f90_struct
         implicit none
      
         ! 定义一个结构体，里面有一个数组指针
         type :: vector
            integer :: n = 0
            real, pointer :: data(:) => null()
         end type vector
      
         type(vector) :: v
      
         ! 分配数组
         v%n = 5
         allocate(v%data(v%n))
         v%data = [1.0, 2.0, 3.0, 4.0, 5.0]
      
         print *, "Vector length:", v%n
         print *, "Vector data:  ", v%data
      
         ! 释放数组
         if (associated(v%data)) then
            deallocate(v%data)
         end if
      
      end program f90_struct
      