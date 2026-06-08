      program custom_format_example
      implicit none
   
       real :: val1
       real :: val2
       integer :: count

        val1 = 123456.7890123456789
        val2 = 987654321.0123456789
        count = 42
    
    
        write(6, 100) val1, val2, count


100         format(13X, 'TEST 1234567890 ',/13x,35('-'), 
     &            /14x, 'Value A:       ', 0pe12.5,                             !格式化pe12.5编译器不支持转换需要在前边补充0
     &            /14x, 'Value B:       ', pe12.5
     &            /,/15x, 'Total counts:  ', i0,/)

        end program custom_format_example