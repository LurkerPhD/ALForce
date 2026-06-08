        program prog
        INTEGER :: I
        REAL    :: X
            
        X = 3.7
        I = IFIX(X)  ! I = 3
            
        X = -2.9
        I = IFIX(X)  ! I = -2

        print*,I
        end



