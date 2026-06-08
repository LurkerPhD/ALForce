      subroutine foo
        INTEGER ENTRYS
        ENTRYS = 123
        print*, entrys
        end

      program main
        call foo
        end