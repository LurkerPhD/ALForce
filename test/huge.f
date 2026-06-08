        program HugeExample
            implicit none
            integer big_integer
            real big_real
            double precision big_double
        
            ! 使用 HUGE 函数获取整数类型的最大值
            big_integer = HUGE(big_integer)
        
            ! 输出最大值
            print *, "整数的最大值是：", big_integer
        
            ! 使用 HUGE 函数获取整数类型的最大值
            big_real = HUGE(big_real)
        
            ! 输出最大值
            print *, "整数的最大值是：", big_real
        
            ! 使用 HUGE 函数获取整数类型的最大值
            big_double = HUGE(big_double)
        
            ! 输出最大值
            print *, "整数的最大值是：", big_double
        
        end program HugeExample
        