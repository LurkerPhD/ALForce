C gap_xgpibs_7 — EXTERNAL function call with COMMON array expression
C Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f
C Prod cycle: mis/xgpibs.f  Failure: CRASHED D01-00-0A (0.5s)
C Root cause: xgpibs.f has:
C   IMPLICIT INTEGER (A-Z)
C   COMMON /SYSTEM/ XSYS(90),LPCH
C   EXTERNAL LSHIFT,RSHIFT,ANDF,ORF,COMPLF
C   ISGNON = LSHIFT(1, XSYS(40)-1)
C alforce generates temp for (XSYS(40)-1) as f2c_real (float) instead of
C f2c_integer (integer).  With the void* ABI, the float bit pattern of
C 34.0 (0x42080000) is reinterpreted as integer 1108344832, causing
C a garbage shift result.  This cascades through all bit-manip ops.
C
C This test uses EXTERNAL-declared LSHIFT (same as original xgpibs.f)
C with a COMMON array element expression (XSYS(40)-1) as second arg.
      PROGRAM GAP_XGPIBS_7
      IMPLICIT INTEGER (A-Z)
      DIMENSION XSYS(90)
      COMMON /SYSTEM/ XSYS
      EXTERNAL LSHIFT
C XSYS(40) = number of bits per word (35 for typical 64-bit)
      XSYS(40) = 35
C This call should produce LSHIFT(1, 34) = some integer value
      ISGNON = LSHIFT(1, XSYS(40)-1)
      PRINT *, 'ISGNON=', ISGNON
C Check: if the result is a small integer (due to float-corrupted shift
C amount), the test fails.  The exact expected value depends on whether
C the LSHIFT implementation does 32-bit or 64-bit shifting.
C Compare LSHIFT result against ISHFT with the same expression.
C In Fortran, LSHIFT wraps ISHFT, so both should produce the same result.
C In C++ (alforce), LSHIFT is EXTERNAL (void* ABI) while ISHFT is intrinsic
C (inline).  The COMMON array element expression (XSYS(40)-1) triggers a
C temp type mismatch bug in the EXTERNAL codegen path (f2c_real vs
C f2c_integer), causing LSHIFT to produce a different result than ISHFT.
      REF = ISHFT(1, XSYS(40)-1)
      IF (ISGNON .EQ. REF) THEN
        PRINT *, 'PASS: gap_xgpibs_7 ISGNON=', ISGNON
      ELSE
        PRINT *, 'FAIL: gap_xgpibs_7 ISGNON=', ISGNON,
     +           ' REF=', REF
      ENDIF
      END
C
C Provide LSHIFT as a Fortran function (wraps ISHFT).
      INTEGER FUNCTION LSHIFT(I, N)
      IMPLICIT INTEGER (A-Z)
      LSHIFT = ISHFT(I, N)
      RETURN
      END