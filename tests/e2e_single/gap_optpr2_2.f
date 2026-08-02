C gap_optpr2_2 — EQUIVALENCE chain through COMMON: local Y -> PARM -> CORE
C Source: benchmarks/NASTRAN-95/source/mis/optpr2.f
C   EQUIVALENCE (Y(1),IY(1),PARM(8)), (CORE(1),MAX,PARM(1))
C
C deepf2c makes Y a local f2c::arr<f2c_real>(15) but IY(1) = Y(1) = PARM(8) = CORE(8).
C Through the COMMON chain, IY(J) should map to CORE(J+7).  J can be large (>100).
C deepf2c's 15-element Y buffer overflows, while Fortran's COMMON CORE(100) works.
C
C Fortran: OK (maps to COMMON via EQUIVALENCE chain)
C deepf2c: FAIL (SEGFAULT — IY writes past local Y allocation)
      PROGRAM GAP_OPTPR2_2
      INTEGER IY(15), PARM(15)
      REAL Y(15)
      COMMON /MYCOM/ CORE(100)
      EQUIVALENCE (Y(1), IY(1), PARM(8))
      EQUIVALENCE (CORE(1), PARM(1))

C Y(1) = IY(1) = PARM(8) = CORE(8).  deepf2c allocates Y(15) locally.
C IY(J) for J > 15 overflows Y's local buffer. Through COMMON it maps to CORE(J+7).

      IY(15) = 12345
      IY(50) = 67890
      IY(80) = 99999
      PRINT *, 'IY(15)=', IY(15), 'IY(50)=', IY(50), 'IY(80)=', IY(80)

      IF (IY(15) .EQ. 12345 .AND.
     +    IY(50) .EQ. 67890 .AND.
     +    IY(80) .EQ. 99999) THEN
        PRINT *, 'PASS: gap_optpr2_2'
      ELSE
        PRINT *, 'FAIL: gap_optpr2_2'
      ENDIF
      END
