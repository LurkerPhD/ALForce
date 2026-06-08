        subroutine tqlxc(n,d)
        real*8 p1
        integer n
        complex*16 d,done
        dimension d(n)
        p1=done/abs(d(1))
        write(*,*),p1
        end
        

        program main
                
                integer n
                complex*16 d
                parameter(n=256)
                dimension d(n)
                call tqlxc(n,d)
                
        end


