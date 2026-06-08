      program  prog
        Integer a,b,c
        pointer(ptr1, a),(ptr2,b),(ptr3,c)
        ptr1 = malloc(10)
        ptr2 = malloc(10)
        ptr3 = malloc(10)
        a = 1
        b = 2
        c = 3
        print*,a,b,c
        ptr1 = loc(b)
        ptr3 = loc(b)
        print*,a,b,c
      end
