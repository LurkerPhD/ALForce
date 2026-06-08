      program main 
        implicit none

      ! 定义数组
        INTEGER int_array(5), i
  
        int_array = (/ 1, 2, 3,
     *   4, 5 /)

        print*, (int_array(i), i=1,5)

      end program