      PROGRAM ComplexNumberExample
      IMPLICIT NONE
      
      ! 定义实数变量
      REAL :: TEST
      
      ! 定义复数变量
      COMPLEX :: result, complex_value, sum_result, product_result
      
      TEST = 2.0

      ! 使用CMPLX函数创建复数 (1.0/TEST, 0.0)
      result = CMPLX(1.0/TEST)
      
      ! 创建另一个复数 (3.0, 4.0)
      complex_value = CMPLX(3.0, 4.0)
      
      ! 复数加法
      sum_result = result + complex_value
      
      ! 复数乘法
      product_result = result * complex_value
      
      ! 输出结果
      PRINT *, 'TEST 值: ', TEST
      PRINT *, 'result 值: ', result
      PRINT *, 'complex_value 值: ', complex_value
      PRINT *, 'sum_result 值: ', sum_result
      PRINT *, 'product_result 值: ', product_result
      
      ! 计算复数的模和辐角
      ! PRINT *, 'complex_value 的模: ', ABS(complex_value)
      ! PRINT *, 'complex_value 的辐角: ', ATAN2(AIMAG(complex_value), REAL(complex_value))
      
      END PROGRAM ComplexNumberExample