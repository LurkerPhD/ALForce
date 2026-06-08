        program erf_example
            implicit none
            real :: x, result
            
            x = 1.0
            result = ERF(x)  ! 计算 erf(1.0)
            
            print *, 'x =', x
            print *, 'erf(x) =', result
        end program erf_example