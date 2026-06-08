        PROGRAM main

        use iso_c_binding
        CHARACTER*5 STR1 ! 没问题
        CHARACTER(5) STR2 ! 出问题
        str1 = "hello"
        str2 = "world"
        print *, str1, " ", str2
        END
