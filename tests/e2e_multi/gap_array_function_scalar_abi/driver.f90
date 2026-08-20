! gap_array_function_scalar_abi — native Fortran entry point.
! Calls the converted CALLER subroutine (caller.cpp) which invokes the
! external array-valued function ARRFN (kept native Fortran, mirroring
! MITC4_CARTESIAN_LOCAL_BASIS.f90 staying .f90 in the MYSTRAN mixed build).
      PROGRAM DRIVER
      CALL CALLER()
      END
