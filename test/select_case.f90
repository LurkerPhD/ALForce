subroutine foo(x)
    IMPLICIT NONE
    INTEGER :: x, some_arr(3,2)

    some_arr(3,2)=x


    ! PRINT *, 'Enter an integer value for x:'

    SELECT CASE (some_arr(3,2))
    CASE (: -1)
        PRINT *, x, ' is negative.'
    CASE (0)
        PRINT *, x, ' is zero.'
    CASE (1,2)
        PRINT *, x, ' is 1 ~ 2.'
    CASE (3:10)
        PRINT *, x, ' is 3 ~ 10.'
    CASE DEFAULT
        PRINT *, x, ' is greater than 10.'
    END SELECT
end subroutine

    program name
        implicit none

        call foo(-2)
        call foo(-1)
        call foo(0)
        call foo(1)
        call foo(2)
        call foo(3)
        call foo(4)
        call foo(8)
        call foo(10)
        call foo(11)
        call foo(16)
        call foo(32)
        
    end program name
