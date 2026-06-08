      program test_sizeof
      implicit none

      ! 定义不同类型的变量
      integer int_var
      real real_var
      double precision double_var
      character(len=10) char_var
      logical log_var

      ! 定义数组
      integer int_array(10)
      real real_array
      dimension real_array(5, 3)
      double precision double_array(2, 2, 2)


      ! 计算并打印不同数据对象和数组的大小
      print *, 'Size of integer: ', SIZEOF(int_var), ' bytes'
      print *, 'Size of real: ', SIZEOF(real_var), ' bytes'
      print *, 'Size of double precision: ', 
     *SIZEOF(double_var), ' bytes'
      print *, 'Size of character(10): ', 
     *SIZEOF(char_var), ' bytes'
      print *, 'Size of logical: ', 
     *SIZEOF(log_var), ' bytes'

      print *, 'Size of integer array (10 elements): ', 
     *SIZEOF(int_array), ' bytes'
      print *, 'Size of real array (5x3 elements): ', 
     *SIZEOF(real_array), ' bytes'
      print *, 'Size of double precision array (2x2x2 elements): ',
     *SIZEOF(double_array), ' bytes'

      end program test_sizeof
