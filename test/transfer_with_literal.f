      PROGRAM main
        character*30 b, a(4)
        character*4 c
        a(1) = "abcdefg"
        a(2) = "2"
        a(3) = "3"
        a(4) = "4"
        c="1234"
        b = transfer(a, c)
        print *, b
        print *,a
      END