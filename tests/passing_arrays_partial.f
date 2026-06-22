      subroutine foo(array)
         integer array(*)
         array(2) = 42
        end

        program prog
        integer array(10)
        array(1) = 10
        array(2) = 20
        array(3) = 30
        array(4) = 40
        array(5) = 50
         print *, 'Array=', array
        call foo(array(3))
         print *, 'Array=', array
        end