! Converted to C++ (calls f2c::rewind -> UnitManager::rewind_unit -> delegate_rewind).
      SUBROUTINE DO_REWIND(U)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: U
      REWIND(U)
      END SUBROUTINE DO_REWIND
