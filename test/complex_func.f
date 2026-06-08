      PROGRAM test_complex_function
      IMPLICIT NONE
      COMPLEX result, create_complex
      REAL a, b

      ! 输入实数部分和虚数部分
      a = 1.0
      b = 2.0

      ! 调用函数，返回复数值
      result = create_complex(a, b)
      PRINT *, 'The result is: ', result
      END

      ! 定义返回复数类型的函数
      COMPLEX FUNCTION create_complex(real_part, imaginary_part)
      IMPLICIT NONE
      REAL real_part, imaginary_part

      ! 生成复数 create_complex = real_part + imaginary_part*i
      create_complex = CMPLX(real_part, imaginary_part)
      END
