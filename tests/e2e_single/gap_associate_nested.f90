! ASSOCIATE with nested constructs, a component selector and write-back:
! the associate name is an alias, so writing through it writes the target.
program gap_associate_nested
  implicit none
  type :: t
    real :: x = 1.0
  end type t
  type(t) :: obj
  real :: a = 2.0, b = 3.0
  associate (r => a, s => b)
    r = r + s
    associate (q => r)
      q = q * 2.0
    end associate
    associate (m => obj%x)
      m = r
    end associate
  end associate
  print '(F6.1,1X,F6.1,1X,F6.1)', a, b, obj%x
end program gap_associate_nested
