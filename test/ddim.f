        PROGRAM dim_example
            IMPLICIT NONE
            REAL :: a, b
            REAL :: result

            ! 输入实数
            a = 5.7
            b = 3.4

            ! 使用 DIM 函数
            result = DDIM(a, b)

            ! 输出结果
            PRINT *, "DDIM(5.7, 3.4) = ", result

            ! 另一个例子
            a = 2.0
            b = 3.5
            result = DIM(a, b)
            PRINT *, "DIM(2.0, 3.5) = ", result
        END PROGRAM dim_example
