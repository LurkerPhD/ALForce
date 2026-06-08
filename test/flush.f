        program multiple_flush_demo
            implicit none
            integer :: i
            
            do i = 1, 3
                ! 第一个输出点及刷新
                print '(A, I1, A)', "开始处理第", i, "个任务..."
                call flush(6)  ! 刷新第一个输出
                
                ! 第二个输出点及刷新
                print '(A, I1, A)', "第", i, "个任务处理中..."
                call flush(6)  ! 刷新第二个输出
                
                ! 第三个输出点及刷新
                print '(A, I1, A)', "第", i, "个任务处理完成"
                call flush(6)  ! 刷新第三个输出
                print *,"-------------------------"
                call flush(6)  ! 刷新分隔线
            end do
            
            print *, "所有任务全部完成！"
            call flush(6)  ! 最后刷新总结果
        end program multiple_flush_demo
