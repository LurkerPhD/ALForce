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
  
      ! 初始化变量
      int_var = 1
      real_var = 1.0
      double_var = 1.0d0
      char_var = 'test'
      log_var = .TRUE.
      
      do i =1 ,5
      int_array(i) = i+3
      enddo
  
      ! 打印 LOC 函数的结果
      PRINT *, 'LOC of integer variable: ', LOC(int_var)
      PRINT *, 'LOC of real variable: ', LOC(real_var)
      PRINT *, 'LOC of double precision variable: ', LOC(double_var)
      PRINT *, 'LOC of character variable: ', LOC(char_var)
      PRINT *, 'LOC of logical variable: ', LOC(log_var)
  
      PRINT *, 'LOC of integer array (first element): ', 
     *LOC(int_array(1))
      PRINT *, 'LOC of real array (first element): ', 
     *LOC(real_array(1, 1))
  
      END PROGRAM test_loc
  