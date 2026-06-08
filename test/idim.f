        PROGRAM idim_example
            IMPLICIT NONE
            INTEGER  a, b
            INTEGER  result

            ! 输入整数
            a = 5
            b = 3

            ! 使用 IDIM 函数
            result = IDIM(a, b)

            ! 输出结果
            PRINT *, "IDIM(5, 3) = ", result

            ! 另一个例子
            a = 2
            b = 3
            result = IDIM(a, b)
            PRINT *, "IDIM(2, 3) = ", result
        END PROGRAM idim_example
