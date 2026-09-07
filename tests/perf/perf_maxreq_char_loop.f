C PERF_REPRO: fixed-CHARACTER(8) copy + compare inside a huge nested counting
C loop — the MAXREQ_OGEL idiom from MYSTRAN modal decks (BD_EIGRL sets the
C subcase workspace bound LSUB = 10240 so the "count output rows" scan runs
C LSUB x METYPE x NELE x 16 times even on tiny models).
C
C Mechanism: gfortran compiles CHARACTER(8) assignment (TYPE = ETYPE(J)) to a
C single 8-byte move and CHARACTER(8) equality (TYPE == ELMTYP(L)) to an inline
C 8-byte compare.  The deepf2c conversion turns them into fstring operator=
C (memset + memcpy, 2 libc calls) and operator== (strncmp, 1 libc call) per
C inner iteration, so the C++ loop pays ~3 libc call sites per iteration where
C Fortran pays ~2 instructions.
C PERF_RATIO 1.1
      MODULE MCHAR
        INTEGER LSUB, METYPE, NELE, IBIT(0:15), GROUT, ELOUT, SINK
        CHARACTER*8 ETYPE(5), ELMTYP(23), TYPE
        DATA ELMTYP /23*'BAR     '/
        DATA ETYPE  /5*'BAR     '/
      END MODULE
      SUBROUTINE COUNTROWS
      USE MCHAR
      INTEGER I, J, K, L, INT_ELEM_ID
      SINK = 0
      DO I = 1, LSUB
        DO L = 1, METYPE
          DO J = 1, NELE
            INT_ELEM_ID = J
            DO K = 0, 15
              TYPE = ETYPE(INT_ELEM_ID)
              IF (TYPE .EQ. ELMTYP(L)) THEN
                SINK = SINK + 1
              ENDIF
            ENDDO
          ENDDO
        ENDDO
      ENDDO
      RETURN
      END
      PROGRAM PERF_MAXREQ_CHAR_LOOP
      USE MCHAR
      LSUB = 10240
      METYPE = 23
      NELE = 5
      IBIT(0) = 1
      IBIT(1) = 2
      GROUT = 1
      ELOUT = 1
      CALL COUNTROWS
      PRINT *, 'sink =', SINK
      END
