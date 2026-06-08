        subroutine example()
            integer :: counter = 0, a  ! initialized data object
            integer:: counter2(2) = 1  ! initialized data object
            integer:: counter3(3) = (/1,2,3/)  ! initialized data object
            ! integer:: counter4(4) = [1,2,3,4]  ! 还不支持，不一定用到，优先级低

            a = counter
            counter = counter + 1
            counter2 = counter2 + 2
            counter3 = counter3 + 3
            ! counter4 = counter4 + 4
            print *, 'a:', a
            print *, 'Counter:', counter
            print *, 'Counter2:', counter2
            print *, 'Counter3:', counter3
            ! print *, 'Counter4:', counter4
        end subroutine example

        program main
            call example()
            call example()
            call example()
        end program main
        