        program dimag_example
        implicit none
        
        complex :: c  ! 声明复数变量
        real :: imag_part  ! 声明实型变量存储虚部
        
        ! 初始化复数 (3.0 + 4.0i)
        c = (3.0, 4.0)
        
        ! 使用 dimag 获取虚部
        imag_part = dimag(c)
        
        ! 输出结果
        print *, '复数: ', c
        print *, '虚部: ', imag_part
        end program dimag_example