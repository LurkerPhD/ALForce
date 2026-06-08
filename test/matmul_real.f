        program matmul_example
            implicit none

            ! 定义矩阵 A (2x3) 和 B (3x2)
            real  A(2,3), B(3,2), C(2,2)
            ! 定义矩阵 AD (2x3) 和 BD (3x2)
            real*8  AD(2,3), BD(3,2), CD(2,2)

            ! 手动初始化矩阵 A
            A(1,1) = 1
            A(1,2) = 2
            A(1,3) = 3
            A(2,1) = 4
            A(2,2) = 5
            A(2,3) = 6

            ! 手动初始化矩阵 B
            B(1,1) = 10
            B(1,2) = 20
            B(2,1) = 30
            B(2,2) = 40
            B(3,1) = 50
            B(3,2) = 60

            ! 使用 MATMUL 进行矩阵乘法
            C = matmul(A, B)

            ! 输出结果（使用基本 PRINT 语句）
            print *, "Result of A * B:"
            print *, C(1,1)
            print *, C(1,2)
            print *, C(2,1)
            print *, C(2,2)

            ! 手动初始化矩阵 AD
            AD(1,1) = 1
            AD(1,2) = 2
            AD(1,3) = 3
            AD(2,1) = 4
            AD(2,2) = 5
            AD(2,3) = 6

            ! 手动初始化矩阵 BD
            BD(1,1) = 10
            BD(1,2) = 20
            BD(2,1) = 30
            BD(2,2) = 40
            BD(3,1) = 50
            BD(3,2) = 60

            ! 使用 MATMUL 进行矩阵乘法
            CD = matmul(AD, BD)

            ! 输出结果（使用基本 PRINT 语句）
            print *, "Result of A * B:"
            print *, CD(1,1)
            print *, CD(1,2)
            print *, CD(2,1)
            print *, CD(2,2)
        end program matmul_example