        program dcos_example
        implicit none
        
        double precision :: x, result
        
        ! 设置角度（弧度）
        x = 1.0
        
        ! 计算余弦值
        result = dcos(x)
        
        ! 输出结果
        print *, '角度(弧度): ', x
        print '(F20.10)', result
        end program dcos_example