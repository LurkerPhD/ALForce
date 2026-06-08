        program prog
        real*8 facmin

        a=23
        b=33
        c=44
        facmin=0.d0

        facmin=min(2.d0,facmin)

        c=MAX(a, b)
        d=MIN(a, b)
        print*, c
        print*, d

        e = MAX(a, b, c)
        e = MIN(a, b, c)
        print*, facmin
        end
