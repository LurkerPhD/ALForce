        program matmul
            INTEGER COLSN,ROWSN
            COLSN = 12345
            ROWSN = 2
            CSN = MOD (COLSN/(10**ABS(1+ROWSN)), 10)
            print*, 'COLSN=', COLSN, 'ROWSN=', ROWSN
            print*, '10**|1+ROWSN|=', 10**ABS(1+ROWSN)
            print*, 'COLSN/DENOM=', COLSN/(10**ABS(1+ROWSN))
            print*, 'CSN=', CSN
        end program matmul
        