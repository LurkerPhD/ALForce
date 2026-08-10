C gap_real_hollerith_array.f — REAL array initialized with Hollerith DATA,
C printed with A4 format (bit-pattern interpretation)
C Source: benchmarks/NASTRAN-95/source/mis/eqmcks.f
C   REAL            HEAD(2,4)
C   DATA    HEAD  / 4HAPPL,4HIED , 4HSPCF,4HORCE,  4HMPCF,4HORCE
C  1,               4H---T,4HOTAL  /
C   WRITE (NOUT,240) CORE      where 240 FORMAT (5X,2A4,1P,6E15.6)
C Prod cycle: eqmckm (mis)  Failure: DIFF (D03-08-1A, SPCFORCE/MPCFORCE/
C   ---TOTAL labels corrupted to garbage bytes)
C Fortran: prints APPLIED / SPCFORCE / MPCFORCE / ---TOTAL via 2A4
C deepf2c: emits hollerith<f2c_integer>("SPCF") assigned into a
C   f2c::arr<f2c_real> element — implicit int->float conversion destroys
C   the bit pattern, so the A4 output is garbage.
      PROGRAM GAP_REAL_HOLLERITH_ARRAY
      REAL HEAD(2,4)
      DATA HEAD / 4HAPPL,4HIED , 4HSPCF,4HORCE, 4HMPCF,4HORCE,
     1            4H---T,4HOTAL  /
      WRITE(*,'(5X,2A4)') HEAD(1,1), HEAD(2,1)
      WRITE(*,'(5X,2A4)') HEAD(1,2), HEAD(2,2)
      WRITE(*,'(5X,2A4)') HEAD(1,3), HEAD(2,3)
      WRITE(*,'(5X,2A4)') HEAD(1,4), HEAD(2,4)
      END
