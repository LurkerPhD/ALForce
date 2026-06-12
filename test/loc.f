      PROGRAM test_loc
      IMPLICIT NONE
  
      ! 定义基本数据类型变量
      INTEGER int_var, i
      REAL real_var
      DOUBLE PRECISION double_var
      CHARACTER(LEN=10) char_var
      LOGICAL log_var
  
      ! 定义数组
      INTEGER int_array(5)
      REAL real_array(3, 3)
  
      
      do i =1 ,5
      int_array(i) = i+3
      enddo
  
      PRINT *, 'LOC of integer array (first element): ', 
     *LOC(int_array(5)) - LOC(int_array(1))
      PRINT *, 'LOC of real array (first element): ', 
     *LOC(real_array(3, 3)) - LOC(real_array(1, 1))
  
      END PROGRAM test_loc
  