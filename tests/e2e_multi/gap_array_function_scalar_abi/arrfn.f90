! gap_array_function_scalar_abi — external array-valued function, kept
! native Fortran in the mixed build (mirrors MITC4_CARTESIAN_LOCAL_BASIS.f90
! whose stem stays .f90 in MYSTRAN).  It is still passed to the pipeline
! (f2c_convert.txt) so deepf2c sees the definition during conversion,
! exactly like the production batch conversion.
      FUNCTION ARRFN( R, S, T )
      REAL(8) :: ARRFN(3,3)
      REAL(8), INTENT(IN) :: R, S, T
      ARRFN(1,1) = R
      ARRFN(2,2) = S
      ARRFN(3,3) = T
      ARRFN(1,2) = 1.0D0
      ARRFN(2,1) = 2.0D0
      ARRFN(1,3) = 3.0D0
      ARRFN(3,1) = 4.0D0
      ARRFN(2,3) = 5.0D0
      ARRFN(3,2) = 6.0D0
      RETURN
      END
