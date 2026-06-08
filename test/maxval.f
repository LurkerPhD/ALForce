            program maxval_example
            implicit none
            
            ! 定义并初始化一个数组
            real :: array(5)
            
            ! 使用 MAXVAL 函数计算数组中的最大值
            real :: max_value
            
            ! 在程序实现中初始化数组
            array(1) = 10.5
            array(2) = 25.3
            array(3) = 15.7
            array(4) = 30.2
            array(5) = 20.1

            max_value = maxval(array)
            
            ! 输出结果
            print *, '数组中的最大值为:', max_value

            end program maxval_example