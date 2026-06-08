      subroutine sub(strings)
      character*(*) strings(*)
      do i=1,2
        call foo(strings(i)(2:2))
      enddo
      end

      subroutine foo(a)
        character*(*) a
        print*, a
      end

      program prog
      character*3 strings(2)
      strings(1) = 'Abc'
      strings(2) = 'dEF'
      call sub(strings)
      end
