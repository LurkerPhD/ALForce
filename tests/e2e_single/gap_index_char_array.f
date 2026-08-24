C gap_index_char_array.f — elemental INDEX on a CHARACTER array
C
C     r = INDEX(c, 'ET')  — elemental intrinsic applied to a character
C     array (each element searched).  The runtime had scalar fstring /
C     fstring_view overloads but no arr<fstring<N>,ND> overload.
C
C Fortran:    2 2
C deepf2c:    BUILD_FAIL (no f2c::index overload for a character array)
      program p
      character*3 :: c(2)
      integer :: r(2)
      c(1) = 'SET'
      c(2) = 'SET'
      r = index(c, 'ET')
      write(6,*) r(1), r(2)
      end
