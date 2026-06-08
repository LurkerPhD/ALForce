        program main_program
            implicit none
            integer :: i, ifxxx
            integer :: a
            common /test/ a(100)

            ! 初始化数组
            do i = 1, 100
                a(i) = i
            end do

            ! 修正：确保字符串用引号正确终止，不跨行
            ifxxx = a(5) + a(10) + a(11) + a(12)
            print *, "初始计算结果: ", ifxxx

            call modify_array()

            ifxxx = a(5) + a(10) + a(11) + a(12)
            print *, "修改后计算结果:  ", ifxxx

        end program main_program

        subroutine modify_array()
            implicit none
            integer :: a
            common /test/ a(100)

            a(5) = a(5) * 2
            a(10) = a(10) + 100
            a(11) = a(11) - 3
            a(12) = a(12) + a(5)

        end subroutine modify_array