      PROGRAM GAP_XCSA
C Source: benchmarks/NASTRAN-95/source/mis/xcsa.f
C Prod cycle: xcsa  Failure: CRASHED D01-00-0A (0.4s)
C
C Root cause: IMPLICIT INTEGER (A-Z) causes ZCOM (COMMON /BLANK/)
C to be inferred as INTEGER in xcsa but REAL in other files.
C Cross-file F2C_COMMON type mismatch binds at different byte
C widths, corrupting BSS layout → immediate crash on startup.
C
C This test verifies the IMPLICIT INTEGER + multi-COMMON pattern.
      IMPLICIT INTEGER (A-Z)
      CHARACTER UFM*23,UWM*25,UIM*29,SFM*25
      COMMON /XMSSG / UFM,UWM,UIM,SFM
      COMMON /BLANK / ZCOM, CARD(20)
      COMMON /ZZZZZZ/ GBUFF(1)
      COMMON /STIME / TIME
      COMMON /L15L8 / L15, L8, L13
      COMMON /XOLDPT/ ITOP,IBOT,LDIC,NRLFL,ISEQNO
      COMMON /MACHIN/ MACH, IJHALF(3), MCHNAM
      CARD(1) = 42
      IF (CARD(1) .EQ. 42) PRINT *, 'PASS'
      IF (CARD(1) .NE. 42) PRINT *, 'FAIL'
      END
