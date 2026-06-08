      program tmp
        INTEGER JITEMS,I
        JITEMS = 10
        I = 5
        JITEMS = OR( JITEMS, 2**(I-1) )
        print * , JITEMS
      end program tmp