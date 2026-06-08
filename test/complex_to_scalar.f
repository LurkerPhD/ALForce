      PROGRAM ComplexToReal
        COMPLEX Z
        REAL X

        Z = (3.14, 2.71)  ! 复数 Z 的实部为 3.14，虚部为 2.71
        X = Z             ! 隐式转换，取 Z 的实部赋值给 X
        PRINT *, X        ! 输出实部的值：3.14

        END
