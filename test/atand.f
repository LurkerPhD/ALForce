        program test_atand
            implicit none
            real :: x, result_deg
            
            x = 0.0
            result_deg = atand(x)
            print '(F20.10)', result_deg
            
            x = 1.0
            result_deg = atand(x)
            print '(F20.10)', result_deg
            
            x = -1.0
            result_deg = atand(x)
            print '(F20.10)', result_deg
            
            x = 0.577  
            result_deg = atand(x)
            print '(F20.10)', result_deg
            
            x = 1.732  
            result_deg = atand(x)
            print '(F20.10)', result_deg
        end program test_atand
            