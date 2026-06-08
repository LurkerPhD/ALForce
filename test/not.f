      PROGRAM not_example
      INTEGER*4 num, result

      ! 初始化一个整数
      num = 10    ! 二进制: 00000000 00000000 00000000 00001010

      ! 使用 NOT 进行按位取反操作
      result = NOT(num)

      ! 打印结果
      PRINT *, 'Original number: ', num
      PRINT *, 'Result of NOT (bitwise NOT): ', result

      END
