C gap_alg_common.f -- Source: benchmarks/NASTRAN-95/source/mis/alg.f
C Tests that COMMON/BLANK/ with mixed INTEGER and REAL types
C correctly passes values between program and subroutine.
C
C In alg.f, IPRTK (INTEGER) comes from COMMON/BLANK/ and its value
C is assigned to IPRTC (in COMMON/UD3PRT/). If the COMMON layout
C has wrong offsets due to type mismatch (INTEGER vs REAL mixed),
C IPRTC won't be set to 1 and the header won't print.
C
C ifort:   OK (prints: IPRTK = 1)
C deepf2c: FAIL (wrong COMMON/BLANK/ offset, IPRTK not properly read)
      PROGRAM GAP_ALG_COMMON
      INTEGER APRESS, ATEMP, STRML, PGEOM, IPRTK, IFAIL
      REAL SIGN, ZORIGN, FXCOOR, FYCOOR, FZCOOR
      COMMON /BLANK/ APRESS, ATEMP, STRML, PGEOM, IPRTK, IFAIL,
     1               SIGN, ZORIGN, FXCOOR, FYCOOR, FZCOOR

      IPRTK = 1
      WRITE(*,*) IPRTK
      END
