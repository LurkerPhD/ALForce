        PROGRAM TRANSPOSE_DEMO
        INTEGER A(2,3), B(3,2)
        INTEGER I, J

        ! 初始化2x3矩阵A
        DATA A /1,2,3,4,5,6/

        ! 打印原始矩阵
        WRITE(*,10) '原始矩阵 A(2,3):'
        DO 20 I = 1, 2
        WRITE(*,30) (A(I,J), J=1,3)
20    CONTINUE

        ! 使用TRANSPOSE函数转置矩阵
        B = TRANSPOSE(A)

        ! 打印转置后的矩阵
        WRITE(*,10) '转置矩阵 B(3,2):'
        DO 40 I = 1, 3
        WRITE(*,50) (B(I,J), J=1,2)
40    CONTINUE

10    FORMAT(A)
30    FORMAT(3I5)
50    FORMAT(2I5)
        END