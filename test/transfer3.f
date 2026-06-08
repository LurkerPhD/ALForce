        program transfer_example
            implicit none
            
            ! 声明变量
            integer :: a
            integer, target :: b
            character*100 :: output_string

            a=42
            
            ! 使用TRANSFER函数将整数a转换为无类型的可转移对象
            b = transfer(a, 0)
            
            ! 将转换后的值输出到字符串
            write(output_string, '(A, I0)') "Value of b: ", b
            
            ! 输出字符串内容
            print *, output_string
            
        end program transfer_example
