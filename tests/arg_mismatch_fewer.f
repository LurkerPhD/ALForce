c     Argument mismatch: Missing / fewer arguments (ifort)
c     Caller passes FEWER arguments than subroutine expects.
c     The callee accesses uninitialized stack/register values.
c     This is UNDEFINED BEHAVIOR but works in practice in ifort
c     when the "missing" args happen to be at harmless addresses.

      subroutine sub_expects_3(a, b, c)
      real a, b, c
      write(6, '(a,3f6.1)') 'sub_expects_3 got: ', a, b, c
      a = a + 1.0
      end

      subroutine sub_expects_4(a, b, c, d)
      real a, b, c, d
      write(6, '(a,4f6.1)') 'sub_expects_4 got: ', a, b, c, d
      end

c     Subroutine with implicit interface (no declaration in caller)
      subroutine sub_implicit(a, b, c, d)
      integer a, b
      real c, d
      write(6, '(a,2i5,2f6.1)') 'sub_implicit: ', a, b, c, d
      end

      program prog
      real x, y

      x = 1.0
      y = 2.0

c     Call with 2 args, subroutine expects 3 (missing arg = garbage)
      write(6, '(a)') '--- Call with 2 args (expects 3) ---'
      call sub_expects_3(x, y)

c     Call with 1 arg, subroutine expects 4
c     (This compiles in ifort without interface checking)
      write(6, '(a)') '--- Call with 1 arg (expects 4) ---'
      call sub_expects_4(x)

c     Call with type+count mismatch via implicit interface
c     Real values passed where integers expected
      write(6, '(a)') '--- Implicit interface, type mismatch ---'
      call sub_implicit(x, y)

      write(6, '(a)') 'Done'
      end
