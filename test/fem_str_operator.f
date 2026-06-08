        program prog
        CHARACTER*  8 MTRXNM
        MTRXNM = 'KAAX'
        print *, "MTRXNM = ", MTRXNM 
        MTRXNM = 'AA' // MTRXNM
        print *, "MTRXNM = ", MTRXNM 
        MTRXNM = MTRXNM // 'AA'
        print *, "MTRXNM = ", MTRXNM 
        end
