      PROGRAM main
      USE mdata
      ALLOCATE(grid(3,2))
      grid(:,1) = (/3,1,2/)
      grid(:,2) = (/30,10,20/)
      PRINT *, grid(1,1), grid(2,1), grid(3,1)
      PRINT *, grid(1,2), grid(2,2), grid(3,2)
      END PROGRAM main
