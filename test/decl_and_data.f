      subroutine foo
        INTEGER    var1 / 321 /
        CHARACTER*4    var2 / 4HPOOL /
      print*, var1, var2
      end

      program main
        call foo
        end