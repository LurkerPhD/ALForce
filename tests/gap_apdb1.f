      SUBROUTINE APDB1
      INTEGER         CORE
      DIMENSION       IZ(1),Z(1)
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE     (Z(1),CORE(1))
      EQUIVALENCE     (Z(1),IZ(1))

      print*, "Hello from APDB1"
      end
      program main
        call apdb1
      end