        PROGRAM cexp_example
            IMPLICIT NONE
            complex :: z, result

            z = cmplx(1.0, 2.0)  ! z = 1 + 2i
            result = cexp(z)      ! result = e^1 * (cos2 + i sin2) ≈ 1.4687 + 2.2874i
            ! 输出结果
            PRINT *, "cexp : ", result
        END PROGRAM cexp_example


