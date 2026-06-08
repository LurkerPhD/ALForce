        PROGRAM DTANH_example
            DOUBLE PRECISION :: x, result

            ! 定义一个双精度实数
            x = 1.5D0

            ! 计算双曲正切值
            result = DTANH(x)

            ! 输出结果
            write(*,'(a,10f10.4)')  'DTANH(1.5) = ', result
        END PROGRAM DTANH_example
