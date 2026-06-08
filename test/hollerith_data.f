      PROGRAM main
      INTEGER*4 i, iarray(2)
      CHARACTER*10 c
      ! data i /4HABCD/
      ! data iarray /4HABCD, 4H1234/
      data i /3h301/
      data iarray /4H1234, 4H4567/
      data c /10HHELLOWORLD/
      
      ! Hollerith as integer
      PRINT *, 'Hollerith to Integer: ', i

      PRINT *, 'Hollerith to Integer Array: ', iarray

      ! Hollerith as character string
      PRINT *, 'Hollerith to Character: ', c

      END PROGRAM main
