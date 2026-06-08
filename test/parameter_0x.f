        PROGRAM PARAMETER_EXAMPLE   
            INTEGER X, Y, RESULT
            INTEGER NUM
            parameter (X=05,Y=09)

            NUM=1

            DO I=1,NUM
                RESULT = X*Y*NUM
            END DO
        
            PRINT *, '计算结果:', RESULT
            PRINT *, 'X:', x
            PRINT *, 'Y:', y

        END