      subroutine foo(result)
        integer a, result
        save a
        data a /1/

        print *, 'assert: ', (result .eq. a)
        return
      entry foo1
        a = a + 1
        return
      entry foo2
        a = a + 3
        return
      end

      subroutine bar(result)
        integer x, result
        print *, 'assert: ', (result .eq. x)
        return
      entry bar1
        x = 30
        return
      entry bar2
        x = 50
        return
      end

      program main
        call foo(1)
        call foo1
        call foo(2)
        call foo2
        call foo(5)
        call bar1
        call bar(30)
        call bar2
        call bar(50)
      end