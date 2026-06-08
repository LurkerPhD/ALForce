        subroutine foo2
            IMPLICIT INTEGER (A-Z)
            IS1(NUM) = NUM/1000
            IS2(NUM,I1) = (NUM - I1*1000) / 100
            IS3(NUM,I1,I2) = (NUM - I1*1000 - I2*100) / 10
            IS4(NUM,I1,I2,I3) = NUM - I1*1000 - I2*100 - I3*10

            TEMP = 12345
            I = IS1(TEMP)
            J = IS2(TEMP,I)
            K = IS3(TEMP,I,J)
            L = IS4(TEMP,I,J,K)

            print*, I, J, K, L
        end

        subroutine foo1
            implicit none
            REAL RADIUS, VOLUME , R, PI, SPHERE
            PARAMETER ( PI=3.14159 ) 
            SPHERE ( R ) = 4.0 * PI * (R**3) / 3.0 
            RADIUS = 3.2
            VOLUME = SPHERE( RADIUS ) 

            print*, RADIUS, VOLUME
        end
        
        subroutine foo3
            IMPLICIT NONE
            DOUBLE PRECISION ZERO       , ONE       , TEN
            PARAMETER      ( ZERO = 0.D0, ONE = 1.D0, TEN = 10.D0 )
            DOUBLE PRECISION DA1,DB1
            DOUBLE PRECISION DHYPT
            DHYPT(DA1,DB1) = MAX(DA1,DB1) *
     *       SQRT( ONE + (MIN(DA1,DB1)/MAX(DA1,DB1))**2 )

            write(*,'(10f10.4)') DHYPT( 123,996 )
        end 
        
        program statement_function_example


            call foo1
            call foo2
            call foo3
     
        end program statement_function_example
