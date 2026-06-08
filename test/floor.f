        program test_floor
            implicit none
            real :: x1, x2
            integer :: i1, i2
        
            ! 浮点数
            x1 = 3.7
            x2 = -2.3
        
            ! 使用 FLOOR 函数，结果是整数
            i1 = floor(x1)
            i2 = floor(x2)
        
            print *, 'x1 = ', x1, ' floor(x1) = ', i1
            print *, 'x2 = ', x2, ' floor(x2) = ', i2
        
        end program test_floor
        