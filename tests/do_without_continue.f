      program main 
        integer i, j
        j = 0

        do 10 i = 1, 10
            if(i .eq. 5) goto 10
            print *, i
 10     j = j + 1
        print*, 'j = ', j
        end program main
