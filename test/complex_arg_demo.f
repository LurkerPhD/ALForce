        subroutine test1(num)
            implicit none
            integer, intent(inout) :: num  
            integer :: original_num        
            
            original_num = num
            
            num = num**2 + 10

            print *, "原始数值: ", original_num
            print *, "处理后数值 (平方 + 10): ", num
            print *  

        end subroutine test1
        
        subroutine TEST(x)
            implicit none
            complex :: x(*)  ! 复数数组参数
            integer :: i     ! 循环计数器
            
            x(1) = (1.0, 2.0)   ! 形式：(实部, 虚部)
            x(2) = (3.0, 4.0)
            x(3) = (5.0, 6.0)
            x(4) = (7.0, 8.0)
            x(5) = (9.0, 10.0)
            
            print *, "复数数组元素值："
            do i = 1, 5
                write(6, *) x(i)
            end do

            call test1(x)

        end subroutine TEST

        ! 主程序测试
        program main
            implicit none
            complex :: arr(5)
            
            call TEST(arr)

        end program main