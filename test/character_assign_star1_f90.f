
        function print_str(str1, str2)
            integer print_str
            CHARACTER(LEN=*) str1
            CHARACTER(len=*) str2
            print_str = 68
            WRITE(*,*) str1
            WRITE(*,*) str2
        end

      PROGRAM main
        CHARACTER*5 strr
        CHARACTER strr2*4
        integer res
        strr = "Hello"
        strr2 = "Word"
        res = print_str(strr, strr2)
      END
