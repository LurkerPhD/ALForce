! Discriminating variant for gap_dg_associate_10:
! 3-level EXTENDS hierarchy with ASSOCIATE write-through (both unqualified and
! parent-qualified inherited components) and no polymorphism, so F2C_NO_POLY
! remains active in .cpp while poly_parent specializations in .h are guarded.
program associate_10_variant
   type :: a
      integer :: i = 0
   end type a
   type, extends(a) :: b
      integer :: j = 0
   end type b
   type, extends(b) :: c
      integer :: k = 0
   end type c

   type(a) :: x(2)
   type(b) :: y(2)
   type(c) :: z(2)

   associate (x1 => x, y1 => y, z1 => z)
      x1(1)%i = 11
      x1(2)%i = 12
      y1(1)%i = 21
      y1(1)%j = 22
      y1(2)%a%i = 23
      y1(2)%j = 24
      z1(1)%i = 31
      z1(1)%j = 32
      z1(1)%k = 33
      z1(2)%b%a%i = 34
      z1(2)%b%j = 35
      z1(2)%k = 36
   end associate

   if (x(1)%i /= 11 .or. x(2)%i /= 12) stop 1
   if (y(1)%i /= 21 .or. y(1)%j /= 22) stop 2
   if (y(2)%i /= 23 .or. y(2)%j /= 24) stop 3
   if (z(1)%i /= 31 .or. z(1)%j /= 32 .or. z(1)%k /= 33) stop 4
   if (z(2)%i /= 34 .or. z(2)%j /= 35 .or. z(2)%k /= 36) stop 5

   print *, x(1)%i, x(2)%i, y(1)%i, y(2)%a%i, z(1)%i, z(2)%b%a%i, z(2)%k
end program associate_10_variant
