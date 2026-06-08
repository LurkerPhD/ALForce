        program adjustl_example
            implicit none
            character*20 str1, result

            str1 = '   Fortran'
            result = adjustl(str1)

            print*, 'Original string: "', str1, '"'
            print*, 'After ADJUSTL: "', result, '"'
            ! result = adjustr(str1)
            ! print*, 'After ADJUSTR: "', result, '"'
        end program adjustl_example
