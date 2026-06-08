        program nested_labeled_loops
            implicit none
            integer :: i, j, count
            
            count = 0
            
            ! 外层命名无限循环
            outer_loop: do
                i = 1
                
                ! 内层命名无限循环
                inner_loop: do
                    count = count + 1
                    
                    ! 打印当前状态
                    print *, "i =", i, " count =", count
                    
                    ! 控制内层循环
                    if (count == 5) then
                        cycle outer_loop  ! 跳回外层循环开始
                    end if
                    
                    if (count == 10) then
                        exit outer_loop   ! 跳出外层循环
                    end if
                    
                    i = i + 1
                end do inner_loop
                
                print *, "这里不会执行"
                print *, "因为inner_loop是无限循环"
            end do outer_loop
            
            print *, "程序结束，count =", count
        end program nested_labeled_loops