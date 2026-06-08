        program complex_matmul
        implicit none
        double complex A, B, C
        dimension A(2,2), B(2,2), C(2,2)
        double complex AD, BD, CD
        dimension AD(2,2), BD(2,2), CD(2,2)

        ! 初始化 A
        A(1,1) = (1.0, 2.0)
        A(2,1) = (3.0, 4.0)
        A(1,2) = (5.0, 6.0)
        A(2,2) = (7.0, 8.0)
      
        ! 初始化 B
        B(1,1) = (0.0, 1.0)
        B(2,1) = (1.0, 0.0)
        B(1,2) = (2.0, 0.0)
        B(2,2) = (0.0, 2.0)
      
        ! 执行矩阵乘法
        C = matmul(A, B)

        ! 打印结果
        print *, C(1,1)
        print *, C(1,2)
        print *, C(2,1)
        print *, C(2,2)

        ! 初始化 AD
        AD(1,1) = (1.0, 2.0)
        AD(2,1) = (3.0, 4.0)
        AD(1,2) = (5.0, 6.0)
        AD(2,2) = (7.0, 8.0)
      
        ! 初始化 BD
        BD(1,1) = (0.0, 1.0)
        BD(2,1) = (1.0, 0.0)
        BD(1,2) = (2.0, 0.0)
        BD(2,2) = (0.0, 2.0)
      
        ! 执行矩阵乘法
        CD = matmul(AD, BD)

        ! 打印结果
        print *, CD(1,1)
        print *, CD(1,2)
        print *, CD(2,1)
        print *, CD(2,2)

        end program
