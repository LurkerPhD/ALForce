      PROGRAM CABS_example
        COMPLEX Z
        DOUBLE COMPLEX ZD
        REAL RESULT
        DOUBLE precision RESULT_D

        Z = (3.0, 4.0)  ! 定义复数 3 + 4i
        RESULT = CABS(Z)  ! 调用 CABS 函数计算复数的绝对值

        ZD = (3.0, 4.0)  ! 定义复数 3 + 4i
        RESULT_D = CDABS(Z)  ! 调用 CABS 函数计算复数的绝对值

        PRINT *, 'The absolute value of the complex number is: ', RESULT
        PRINT *, 'The absolute value of the complex number is: ', RESULT_D
        END
