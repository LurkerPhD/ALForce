      SUBROUTINE FRRD1D
      COMMON /myblock/ CORE(1)
      DATA IC / 0 /
      CORE(IC+2) = 123
      print *, 'CORE(2) = ', CORE(2)
      END

      program main
      call FRRD1D
      end program main