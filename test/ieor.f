        PROGRAM example_ieor
            INTEGER :: a, b, result

            ! 定义两个整数
            a = 5    ! 二进制表示为 0101
            b = 3    ! 二进制表示为 0011

            ! 计算按位异或
            result = IEOR(a, b)

            ! 输出结果
            PRINT *, 'IEOR(5, 3) = ', result  ! 结果是 6，因为 0101 XOR 0011 = 0110
        END PROGRAM example_ieor
