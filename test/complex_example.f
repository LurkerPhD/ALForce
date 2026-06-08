            PROGRAM ComplexRealExample
            COMPLEX CWORK(100)
            REAL test1
            INTEGER MATA, I

            DATA MATA /10/, I /5/
            DATA test1 /1.0/

            CWORK(10) = (2.0, 3.0)  ! 假设 CWORK(10) 是复数 (2.0 + 3.0i)

            ! 进行加法和乘法，FORTRAN 会自动转换类型
            test1 = test1 + CWORK(MATA + I) * CWORK(MATA + I)

            PRINT *, 'Result of test1: ', test1
            END PROGRAM ComplexRealExample

