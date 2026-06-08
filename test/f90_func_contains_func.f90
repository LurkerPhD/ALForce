        subroutine example
            implicit none
            integer :: a, b

            a = 1
            b=31

            a = adder(a,b)
            call myprint(a)
        contains

            ! 定义一个内部函数
            integer function adder(a, b) 
                integer a, b
                adder = a + b
            end 

            ! 定义一个内部子程序
            subroutine myprint(a)
                integer a
                
                print*, a
            end subroutine myprint

        end 

        program main
            implicit none

            call example
            
        end program main
