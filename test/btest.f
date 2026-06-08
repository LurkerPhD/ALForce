      PROGRAM TestBTEST
        IMPLICIT NONE
        INTEGER :: num, pos
        LOGICAL :: bit_status

        ! 赋值给整数变量
        num = 13  ! 二进制: 1101

        ! 测试每个位的状态
        PRINT *, '13 = 0b1101'
        DO pos = 0, 3
            bit_status = BTEST(num, pos)
            PRINT *, 'Bit position', pos, 'is', bit_status
        END DO
      END PROGRAM TestBTEST
