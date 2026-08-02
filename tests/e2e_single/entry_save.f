      subroutine foo
        integer a, b
        save a, b
        data a /1/, b /2/

        print *, 'foo: a=', a, ' b=', b

      entry foo1
        a = a + 1
        b = b + 1
        return
      entry foo2
        a = a + 3
        b = b + 3
        return
      end

      subroutine bar
        integer x, y
        print *, 'bar: x=', x, ' y=', y
      entry bar1
        x = 30
        y = 40
        return
      entry bar2
        x = 50
        y = 60
        return
      end

      program main
        call foo1
        call foo
        call foo2
        call foo
        call bar1
        call bar
        call bar2
        call bar
      end