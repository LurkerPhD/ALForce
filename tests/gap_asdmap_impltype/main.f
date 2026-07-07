      PROGRAM GAP_ASDMAP_IMPLTYPE
      IMPLICIT INTEGER (A-Z)
      EXTERNAL FUNKY
C     FUNKY starts with 'F'. Under IMPLICIT INTEGER (A-Z) it
C     is INTEGER. Under default rules it would be REAL.
C     FUNKY is defined in helper.f (external to this file).
C     Bug: FUNKY's return value used as argument to OUTERF
C     creates temp with wrong REAL type.
      INTEGER RES
      RES = OUTERF(FUNKY(5), 3)
      WRITE(6, *) RES
      STOP
      END
