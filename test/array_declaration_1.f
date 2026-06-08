      program prog
        integer a(2, 2), b
        dimension b(2,2)
        a = 45
        print*,a

        a(2,2) =a(2,2)-3
        print*,a

        b = a
        print*,b

      end
