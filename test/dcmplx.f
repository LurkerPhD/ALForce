
      program tmp
        REAL P5
        DOUBLE PRECISION a
        POINTER ( ptr, a(2,2) )
        P5 = 1
        print *, DCMPLX( P5 )
        
      end program tmp