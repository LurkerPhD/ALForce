      PROGRAM PrintBinaryRepresentation

        IMPLICIT NONE
        REAL :: num
        INTEGER :: i, int_rep
        CHARACTER*64 binary_str

        ! 赋值给 REAL 变量
        num = 3.1415927

        ! 使用 TRANSFER 将 REAL 类型转换为 INTEGER 类型
        int_rep = TRANSFER(num, int_rep)

        ! 初始化二进制字符串
        binary_str = ' '

        ! 将整数表示转换为二进制字符串
        DO i = 64, 1, -1
            IF (BTEST(int_rep, i-1)) THEN
                binary_str(65-i:65-i) = '1'
            ELSE
                binary_str(65-i:65-i) = '0'
            END IF
        END DO

        ! 打印二进制表示
        PRINT *, 'REAL number:', num
        PRINT *, 'Binary representation: ', binary_str
      END PROGRAM PrintBinaryRepresentation
