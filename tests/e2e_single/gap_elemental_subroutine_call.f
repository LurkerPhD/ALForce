      elemental subroutine sq(x)
      real, intent(inout) :: x
      x = x * x
      end
      program main
      real a(3)
      interface
        elemental subroutine sq(x)
        real, intent(inout) :: x
        end subroutine
      end interface
      a = 2.0
      call sq(a)
      print *, a
      end
