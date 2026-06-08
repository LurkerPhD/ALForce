        program call_matmul
            DOUBLE PRECISION CONV(12,12),MGCONV(12,12),M1(12,12)
            M1 = matmul(TRANSPOSE(CONV),MGCONV)
            print *, M1
        end program call_matmul