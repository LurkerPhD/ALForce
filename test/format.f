       program custom_format_example
        implicit none
        ! 定义示例变量
        real :: val1
        real :: val2
        integer :: count

        val1 = 123456.7890123456789
        val2 = 987654321.0123456789
        count = 42
        
        ! 使用指定的格式输出到屏幕（单元6）
        write(6, 100) val1, val2
        write(6, 200) val1, val2
        ! 格式定义（与你提供的格式一致）
100         format(13X, 'TEST1 es21.13:1234567890 ',/13x,35('-'), 
     &            /14x, 'Value A:       ', es21.13,
     &            /14x, 'Value B:       ', es21.13 )




200         format(13X, 'TEST2 1pe21.13:1234567890 ',/13x,35('-'), 
     &            /14x, 'Value A:       ', 1pe21.13,
     &            /14x, 'Value B:       ', 1pe21.13 )

          
      


        write(*,*),"fable无法转换es格式建议用1pe格式平替"
         end program custom_format_example



!       program example

!       write(kou,1300)

! 1300  format(13x,'RAW automatic time step calculation',/13x,35('-'),
!      &       /14x,'(a) distance considering element size  =',es21.13,
!      &       /14x,'(b) angular velocity of main roll      =',es21.13,
!      &       /14x,'(c) total load case time               =',es21.13,
!      &     /,/15x,'calculated number of steps (a*b*c)    =  ',i0,/)
     
!         end