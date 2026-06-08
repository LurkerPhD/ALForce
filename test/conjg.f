      PROGRAM conjg_example
      IMPLICIT NONE
      COMPLEX :: z, result
      DOUBLE COMPLEX :: z_double, result_double
  
      ! 定义单精度复数 z = 3 + 4i
      z = (3.0, 4.0)
      result = CONJG(z)
  
      ! 输出结果
      PRINT *, "For COMPLEX: z = 3 + 4i"
      PRINT *, "  CONJG(z) = ", result
  
      ! 定义双精度复数 z_double = 5 + 6i
      z_double = (5.0D0, 6.0D0)
      result_double = CONJG(z_double)
  
      ! 输出结果
      write(*,'(a)') "For DOUBLE COMPLEX: z_double = 5 + 6i"
      write(*,'(a,10f10.5,10f10.5)') "  CONJG(z_double) = ",
     1 REAL(result_double), AIMAG (result_double)
      END PROGRAM conjg_example
