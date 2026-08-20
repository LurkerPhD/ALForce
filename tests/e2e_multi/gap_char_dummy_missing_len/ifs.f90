! Interface module so sub.f90's CALL FMT_ES14_6 has an explicit interface
! (mirrors MYSTRAN's Interfaces/FMT_ES14_6_Interface.f90).

      MODULE FMT_ES14_6_Interface
      INTERFACE
         SUBROUTINE FMT_ES14_6 ( V, OUT )
         IMPLICIT NONE
         REAL*8, INTENT(IN)        :: V
         CHARACTER(14), INTENT(OUT) :: OUT
         END SUBROUTINE FMT_ES14_6
      END INTERFACE
      END MODULE FMT_ES14_6_Interface
