        program test_cosd
            real :: angle_deg
            real :: result

            angle_deg = 90.0
            result = cosd(angle_deg)
            print '(F20.10)', result
        end program test_cosd