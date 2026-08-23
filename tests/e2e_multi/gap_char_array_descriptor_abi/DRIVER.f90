! gap_char_array_descriptor_abi — caller side of the repro
! Source: benchmarks/MYSTRAN/Source/LK1/L1C/ELESORT.f90 (current edd-loop stem,
! BUILD_FAIL at ELESORT.cpp:52)
!
! ELESORT calls SORT_INT3_CHAR2(SUBR_NAME, '...', NELE, ESORT1, ESORT2, EPNT,
! ETYPE, EOFF): the actuals ETYPE (CHARACTER(8) ALLOCATABLE) and EOFF
! (CHARACTER(1) ALLOCATABLE) are whole CHARACTER arrays imported from the
! MODEL_STUF module.  deepf2c's generated ELESORT.cpp emits
!   F2C_ABI_PROC(sort_int3_char2)(subr_name.data(), _f2c_cat_1.data(), &nele,
!     esort1.base(), esort2.base(), epnt.base(), etype.data(), eoff.data(), ...)
! etype/eoff are f2c::fortran_array<f2c::fstring<N>,1> (descriptor view, no
! .data() member) -> "expression cannot be used as a function".
!
! This PROGRAM reproduces the same call shape; deepf2c converts it to DRIVER.cpp.
      PROGRAM DRIVER
      USE GAP_CHAR_ARR_MOD
      IMPLICIT NONE
      INTEGER :: I
      INTEGER :: NELE
      NELE = 4
      ALLOCATE( ESORT1(NELE), ESORT2(NELE), EPNT(NELE), ETYPE(NELE), EOFF(NELE) )
! Element-by-element initialization (same shape as ELESORT's
! "ESORT1(I) = EDAT(EPNT(I))" loop — no array constructors, keeps the repro
! focused on the CHARACTER-array ABI bug only).
      ESORT1(1) = 31; ESORT1(2) = 11; ESORT1(3) = 41; ESORT1(4) = 21
      ESORT2(1) =  1; ESORT2(2) =  2; ESORT2(3) =  3; ESORT2(4) =  4
      EPNT(1)   =  1; EPNT(2)   =  9; EPNT(3)   = 15; EPNT(4)   = 19
      ETYPE(1)  = 'B1      '; ETYPE(2) = 'E1      '
      ETYPE(3)  = 'R1      '; ETYPE(4) = 'T2      '
      EOFF(1)   = 'Y'; EOFF(2) = 'N'; EOFF(3) = 'Y'; EOFF(4) = 'N'
      WRITE(*,*) 'BEFORE SORT'
      CALL SORTI ( 'DRIVER', 'ESORT1, ESORT2, EPNT, ETYPE, EOFF', NELE, ESORT1, ESORT2, EPNT, ETYPE, EOFF )
      WRITE(*,*) 'AFTER SORT'
      DO I = 1, NELE
         WRITE(*,'(I6,1X,I6,1X,I6,1X,A,1X,A)') ESORT1(I), ESORT2(I), EPNT(I), ETYPE(I), EOFF(I)
      END DO
      WRITE(*,*) 'GAP_SELFCHECK_PASS'
      END PROGRAM DRIVER
