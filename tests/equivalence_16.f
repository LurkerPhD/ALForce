      program CNORM
      COMMON /CINVPX/  FILEK(7)
      EQUIVALENCE      (NCOL,FILEK(2))
      data FILEK /1, 2, 3, 4, 5, 6, 7/
      print*, ncol, filek(2)
      end