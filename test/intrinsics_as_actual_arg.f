      subroutine foo(a)
        integer a
        print*, a
        end

        subroutine bar(a)
            character*(*) a
            print*, '|', a, '|'
            end
      
      program main
        integer b
        character*10 c
        b = -123
        call foo(abs(b))

        c="   hello  "
        call bar(trim(c))
        end