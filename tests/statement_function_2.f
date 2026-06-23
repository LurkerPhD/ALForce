        subroutine foo1
            F(A) = 2.0 * A
            F2(B) = 3.0 * B
            A = 1.0
            B = 2.0
            PRINT *, 'A=', A, ' B=', B, ' F(A)=', F(A), ' F2(B)=', F2(B)
        end
        
        program statement_function_example

            call foo1
     
        end program statement_function_example
