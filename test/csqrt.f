        PROGRAM csqrt_example
            IMPLICIT NONE
            COMPLEX z, result

            ! 定义复数 z = 3 + 4i
            z = (3.0, 4.0)

            ! 使用 CSQRT 函数计算复数的平方根
            result = CSQRT(z)

            ! 输出结果
            PRINT *, "CSQRT(3 + 4i) = ", result
        END PROGRAM csqrt_example
