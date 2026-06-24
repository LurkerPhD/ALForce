        subroutine test
        common /my_common1/ a
        common /my_common2/ b
        a = 1
        b = 2
        a = b
        end subroutine test

        program main
        common /my_common1/ a
        common /my_common2/ b
        call test
        print*, 'After copy: a = ', a, ' b = ', b
        end program main
