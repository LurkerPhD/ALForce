      program infinite_loop
        implicit none

        integer :: i

        i = 0

        ! 无限循环
        do
            i = i + 1
            print *, 'This is iteration number ', i
            ! 在某个条件下退出循环
            if (i >= 10) then
                print *, 'Exiting the loop.'
                exit
            end if
        end do

        ! 程序退出
        print *, 'Stopping the program.'
        stop

      end program infinite_loop
