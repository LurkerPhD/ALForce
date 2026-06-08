        program test_sind
            implicit none
            real :: angle_deg, result
            
            ! 测试几个常见角度
            angle_deg = 0.0
            result = sind(angle_deg)
            print '(F20.10)', result
            
            angle_deg = 30.0
            result = sind(angle_deg)
            print '(F20.10)', result
            
            angle_deg = 90.0
            result = sind(angle_deg)
            print '(F20.10)', result
            
            angle_deg = 180.0
            result = sind(angle_deg)
            print '(F20.10)', result
        end program test_sind