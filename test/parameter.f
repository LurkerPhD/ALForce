        program main
        implicit none

        integer THRESHOLD
        parameter (THRESHOLD=100)
        integer :: value

        value = 75
        print *, '常量THRESHOLD = ', THRESHOLD
        call check_value(value, THRESHOLD)  
        
        stop
        end

        subroutine check_value(val, limit)
        implicit none
        integer val, limit 
        
        if (val > limit) then
            print *, val, ' 超过阈值 ', limit
        else
            print *, val, ' 未超过阈值 ', limit
        end if
        
        return
        end
