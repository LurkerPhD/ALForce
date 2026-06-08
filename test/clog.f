        PROGRAM CLOG_example
            COMPLEX z
            COMPLEX result

            ! 定义一个复数 z = 1 + 1i
            z = (1.0, 1.0)

            ! 使用 CLOG 计算复数的自然对数
            result = CLOG(z)

            ! 输出计算结果
            PRINT *, 'CLOG(1 + 1i) = ', result
        END PROGRAM CLOG_example
