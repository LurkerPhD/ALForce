        program prog
        implicit none
        ! character(len=8) :: current_time
        ! character*8 t
        ! 普通 INTEGER 数组
        INTEGER TEST(5)
        ! 与 函数 time同名
        INTEGER TIME(5)
        INTEGER i

        
        ! call time(t)
        ! write(6, '(a)') t
        
        ! 给数组赋值
        do i = 1, 5
                TEST(i) = i * 1
        end do

        ! 给数组赋值
        do i = 1, 5
                TIME(i) = i * 10
        end do

        
        ! 打印数组内容
        print *, '数组内容为：'
        do i = 1, 5
                print *, 'TIME(', i, ') = ', TIME(i)
                print *, 'TEST(', i, ') = ', TEST(i)
        end do

        end
