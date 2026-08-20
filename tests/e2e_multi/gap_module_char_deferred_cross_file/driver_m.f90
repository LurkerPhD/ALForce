! gap_module_char_deferred_cross_file — driver.
! Calls COUNTER_INIT_M with 'HELLO' and prints LEN/TRIM of the module
! variable COUNTER_PREFIX; Fortran output: "5 HELLO".
!
! Fortran:   PASS (prints 5 HELLO, exit 0)
! deepf2c:   FAIL (C++ build fails on counter_init_m.cpp — resize)
PROGRAM GAP_MODULE_CHAR_DEFERRED_CROSS_FILE
   USE SCONTR_M, ONLY: COUNTER_PREFIX
   IMPLICIT NONE
   CALL COUNTER_INIT_M('HELLO')
   WRITE(*,*) LEN(COUNTER_PREFIX), TRIM(COUNTER_PREFIX)
END PROGRAM GAP_MODULE_CHAR_DEFERRED_CROSS_FILE
