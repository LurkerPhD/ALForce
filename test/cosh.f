      PROGRAM hyperbolic_functions_example
      IMPLICIT NONE
      REAL x_real, result_cosh_real, result_sinh_real, result_tanh_real
      DOUBLE PRECISION x_double, result_cosh_double,
     * result_sinh_double, result_tanh_double
      COMPLEX x_complex, result_cosh_complex, result_sinh_complex, 
     *result_tanh_complex

      ! 实数计算
      x_real = 1.5
      result_cosh_real = COSH(x_real)
      result_sinh_real = SINH(x_real)
      result_tanh_real = TANH(x_real)
      PRINT *, "For REAL: x = 1.5"
      PRINT *, "  COSH(1.5) = ", result_cosh_real
      PRINT *, "  SINH(1.5) = ", result_sinh_real
      PRINT *, "  TANH(1.5) = ", result_tanh_real

      ! 双精度计算
      x_double = 1.5D0
      result_cosh_double = COSH(x_double)
      result_sinh_double = SINH(x_double)
      result_tanh_double = TANH(x_double)
      PRINT *, "For DOUBLE PRECISION: x = 1.5D0"
      write(*,'(a,10f10.5)')"  COSH(1.5D0) = ", result_cosh_double
      write(*,'(a,10f10.5)')"  SINH(1.5D0) = ", result_sinh_double
      write(*,'(a,10f10.5)')"  TANH(1.5D0) = ", result_tanh_double

      ! 复数计算
      x_complex = (1.0, 1.0)  ! 定义复数 1 + i
      result_cosh_complex = COSH(x_complex)
      result_sinh_complex = SINH(x_complex)
      result_tanh_complex = TANH(x_complex)
      PRINT *, "For COMPLEX: x = 1 + i"
      PRINT *, "  COSH(1 + i) = ", result_cosh_complex
      PRINT *, "  SINH(1 + i) = ", result_sinh_complex
      PRINT *, "  TANH(1 + i) = ", result_tanh_complex
      END PROGRAM hyperbolic_functions_example
