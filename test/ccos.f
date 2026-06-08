        PROGRAM ccos_example
            IMPLICIT NONE
            COMPLEX z, result

            ! 定义复数 z = 1 + i
            z = (1.0, 1.0)

            ! 使用 CCOS 函数计算复数的余弦值
            result = CCOS(z)

            ! 输出结果
            PRINT *, "CCOS(1 + i) = ", result
        END PROGRAM ccos_example
