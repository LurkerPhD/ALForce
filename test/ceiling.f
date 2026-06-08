        program test_ceiling
            implicit none
            real :: x1, x2
            integer :: i1, i2
        
            x1 = 3.7
            x2 = -2.3
        
            ! 使用 CEILING 内置函数
            i1 = ceiling(x1)
            i2 = ceiling(x2)
        
            print *, 'x1 = ', x1, ' ceiling(x1) = ', i1
            print *, 'x2 = ', x2, ' ceiling(x2) = ', i2
        
        end program test_ceiling
        