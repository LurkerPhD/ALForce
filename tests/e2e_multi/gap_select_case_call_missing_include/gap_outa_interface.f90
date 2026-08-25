! Interface module mirroring MYSTRAN Interfaces/OUTA_HERE_Interface.f90 —
! it declares the external SUBROUTINE GAP_OUTA that GAP_CALL invokes.
      MODULE GAP_OUTA_Interface
      INTERFACE
         SUBROUTINE GAP_OUTA ( X )
         CHARACTER(1), INTENT(IN) :: X
         END SUBROUTINE GAP_OUTA
      END INTERFACE
      END MODULE GAP_OUTA_Interface
