        PROGRAM CRAY_POINTER_DEMO
        common /test/ A 
        
        A = 100
        call FUNC

        END

        subroutine FUNC
        common /test/ A 
        REAL    BUF(5)
        POINTER (A, B)

        ! print*, "A =", A

        A = LOC(BUF)

C     给 BUF 赋值
        BUF(1) = 10.0
        BUF(2) = 20.0
        BUF(3) = 30.0
        BUF(4) = 40.0
        BUF(5) = 50.0

        
C     用 B 访问并修改数组
        PRINT *, 'BUF: ', BUF
        PRINT *, 'B : ', B
        end 
