        program complex_demo
        implicit none
        complex :: test  ! 声明复数变量test
        
        ! 初始化复数：实部2.0，虚部3.0
        test = (2.0, 3.0)
        
        print *, "主程序中初始复数: ", test
        
        ! 将复数test作为参数传递给子程序XXX
        call XXX(test)
        
        print *, "主程序中修改后的复数: ", test
        
        stop
        end program complex_demo
        
        
        subroutine XXX(z)
        implicit none
        complex, intent(inout) :: z  ! 复数参数，可读写
        complex :: a, b  ! 定义两个复数用于加减操作
        
        print *, "子程序中接收的复数: ", z
        
        ! 定义两个复数：a=(1.0, 2.0)，b=(3.0, 1.0)
        a = (1.0, 2.0)
        b = (3.0, 1.0)
        
        ! 先执行复数加法：z = z + a
        z = z + a
        print *, "加法操作后 (z + a): ", z
        
        ! 再执行复数减法：z = z - b
        z = z - b
        print *, "减法操作后 (z - b): ", z
        
        return
        end subroutine XXX
