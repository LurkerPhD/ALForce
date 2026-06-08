      PROGRAM main
      INTEGER*4 iarray(2)
      CHARACTER*4 carray(2)
      data iarray /302, 303/
      data carray /3H302, 3H303/

      PRINT *, 'Hollerith to Integer Array: ', iarray
      PRINT *, 'Hollerith to Integer Array: ', carray

      END PROGRAM main
