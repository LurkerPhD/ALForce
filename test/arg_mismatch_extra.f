c     Argument mismatch: Extra actual arguments (ifort common)
c     Caller passes MORE arguments than subroutine expects.
c     Extra arguments are passed on the stack/registers but ignored.
c     This works in ifort because arguments are passed by reference
c     and the callee simply never accesses the extra ones.

      subroutine sub_few(a, b)
      real a, b
      write(6, '(2f6.1)') a, b
      a = a + 1.0
      end

      subroutine sub_few_int(n, x)
      integer n
      real x
      write(6, '(i3, f6.1)') n, x
      end

      program prog
      real x, y, z, w

      x = 1.0
      y = 2.0
      z = 3.0
      w = 4.0

c     Call with 3 args, subroutine expects 2 (extra ignored)
      write(6, '(a)') 'Call sub_few with 3 args (expects 2):'
      call sub_few(x, y, z)
      write(6, '(3f6.1)') x, y, z

c     Call with 4 args, subroutine expects 2
      write(6, '(a)') 'Call sub_few with 4 args (expects 2):'
      call sub_few(x, y, z, w)
      write(6, '(4f6.1)') x, y, z, w

c     Integer subroutine with extra args
      write(6, '(a)') 'Call sub_few_int with extra arg:'
      call sub_few_int(10, x, y)
      write(6, '(i3, 2f6.1)') 10, x, y
      end
