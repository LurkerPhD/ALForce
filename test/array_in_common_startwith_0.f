        program main
        Integer           a
        Common / foo / a(0:2)
        Common / foo1 / b(0:2, 2)
        Common / foo2 / c(0:2, 1:2)
        data b / 10, 20, 30, 40, 50, 60/
        data c / 100, 200, 300, 400, 500, 600/
        
        a = (/1,2,3/)
        print*,a, b, c
        print*,a(2)
        end