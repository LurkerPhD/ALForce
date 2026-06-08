      PROGRAM main
        INTEGER a,b
        CHARACTER*4 c
        a = 1
        b = 2
        IF( a.eq.1.neqv.b.eq.2) THEN
          print *, 111
        else
          print *, 222
        ENDIF
        IF( a .EQ. 1 .neqv. c .EQ. 'EMAS' ) THEN
          print *, 333
        else
          print *, 444
        ENDIF
      END