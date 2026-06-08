        PROGRAM bitwise_or_example
            INTEGER :: x, y, result

            x = 5    ! 二进制: 101
            y = 3    ! 二进制: 011
            result = OR(x, y)  ! 结果为 7 (二进制: 111)

            PRINT *, "x =", x, "(二进制: 101)"
            PRINT *, "y =", y, "(二进制: 011)"
            PRINT *, "OR(x, y) =", result, "(二进制: 111)"
        END PROGRAM