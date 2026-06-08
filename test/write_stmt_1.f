        program prog
        x = 23
        write(*,*) x, f(x)  ! Not allowed because f() does I/O.
        end
        function f(X)
        integer f
        write(*,*) x
        f = x*2
        RETURN
        end
