        program labeled_loop_demo
            implicit none
            integer :: i, j

        !=============================
        ! 外层循环使用 loop1 标签
        !=============================
        loop1: do i = 1, 5
            print *, '--- Start of loop1 iteration i =', i

            do j = 1, 4
                if (j == 2) then
                    print *, 'cycle loop1 触发'
                    cycle loop1     ! 跳过内层和外层剩余语句，直接进入下一个 i
                end if

                if (j == 3) then
                    print *, 'exit loop1 触发'
                    exit loop1    
                end if

                print *, 'loop j =', j
            end do

            print *, '这一行通常会执行'
            print *, '但当 cycle loop1 后不会到达这里'
        end do loop1

        print *, 'Program finished.'
        end program labeled_loop_demo
