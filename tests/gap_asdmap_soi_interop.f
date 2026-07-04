C Test: gap for asdmap's SOF interaction issue
C When asdmap.f is converted to C++ and linked with the Fortran
C SOF/MDS runtime, it produces different SOF output (SIZE OF FILE
C messages appear at incorrect positions). This test captures the
C minimal pattern: a subroutine that calls sofi/sofioi after
C modifying COMMON block data via EQUIVALENCE aliases.
      SUBROUTINE ASDMAP_LITE
      IMPLICIT INTEGER (A-Z)
      COMMON /SYSTEM/ SYS(90), LPCH
      EQUIVALENCE (IBUF, SYS(1)), (OUTT, SYS(2))
      WRITE(6, *) 'HELLO FROM ASDMAP_LITE'
      END
      PROGRAM MAIN
      CALL ASDMAP_LITE
      END
