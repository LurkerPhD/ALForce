        program fortran_and_example
            implicit none

            ! 定义测试用例
            integer :: a, b, result1, result2

            ! 测试用例1: 基本按位与操作
            a = 10  ! 二进制: 1010
            b = 12  ! 二进制: 1100
            result1 = AND(a, b)  ! 期望结果: 1000 (8)

            ! 测试用例2: 检查特定位
            a = 255 ! 二进制: 11111111
            b = 15  ! 二进制: 00001111
            result2 = AND(a, b)  ! 期望结果: 00001111 (15)

            ! 输出结果
            print *, "测试用例1:"
            print *, "AND(a, b) = ", result1
            print *

            print *, "测试用例2:"
            print *, "AND(a, b) = ", result2
        end program fortran_and_example