      PROGRAM main
      USE mdata
      INTEGER :: n
      n = 3
      ALLOCATE(grid(n,2))
      grid(:,1) = (/3,1,2/)
      grid(:,2) = (/30,10,20/)
      CALL mysort(n, grid)
      PRINT *, 'grid after call:', grid(1,1), grid(2,1), grid(3,1)
      END PROGRAM main
