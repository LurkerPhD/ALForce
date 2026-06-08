        program main 
            integer ptr
            pointer(ptr,a(5))
            common /system/ ptr, b
            integer a, b
            ptr = malloc(5*8) ! 这里设小了会炸
            b=1
            a(1) = 1
            a(2) = 2
            a(3) = 3
            a(4) = 4
            a(5) = 5

            write(*,*) a

            call free(ptr)

            end

