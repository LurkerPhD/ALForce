        program xor_vs_ieor
            implicit none

            integer :: a, b
            logical :: x, y

            a = 15
            b = 6
            x = .true.
            y = .false.
            ! 按位异或 - 返回整数
            print *, "XOR 结果: ", XOR(a, b)  ! 输出 9

            ! 错误用法：不能直接对整数使用 .XOR.
            ! print *, a .XOR. b  ! 编译错误
        end program xor_vs_ieor