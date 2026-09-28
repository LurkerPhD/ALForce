        program matmul_example
            implicit none

            ! 定义矩阵 A (2x3) 和 B (3x2)
            ! REAL(4): BLAS sgemm.  MATMUL only has an s/d/c/z BLAS kernel,
            ! so the element type here is one of those four.
            real :: A(2,3), B(3,2), C(2,2)

            ! 手动初始化矩阵 A
            A(1,1) = 1.0
            A(1,2) = 2.0
            A(1,3) = 3.0
            A(2,1) = 4.0
            A(2,2) = 5.0
            A(2,3) = 6.0

            ! 手动初始化矩阵 B
            B(1,1) = 10.0
            B(1,2) = 20.0
            B(2,1) = 30.0
            B(2,2) = 40.0
            B(3,1) = 50.0
            B(3,2) = 60.0

            ! 使用 MATMUL 进行矩阵乘法
            C = matmul(A, B)

            ! 输出结果（使用基本 PRINT 语句）
            print *, "Result of A * B:"
            print *, C(1,1)
            print *, C(1,2)
            print *, C(2,1)
            print *, C(2,2)
        end program matmul_example