C gap_idate_year_overflow.f — Source: benchmarks/NASTRAN-95/source/mds/tdate.f
C Prod cycle: tdate   Failure: DIFF (D01-00-0A)
C
C Root cause: gfortran's IDATE intrinsic returns the FULL year
C (e.g. 2026) in element 3.  tdate.f computes DATE(3) = DATE1(3)-2000,
C expecting the full year (2026-2000 = 26).  alforce's runtime
C f2c::idate() (src/runtime/fortran_string.h) instead returns
C (tm_year+1900) % 100 = 26, so the C++ version computes 26-2000 =
C -1974, which overflows the I2 format and prints '**'.
C
C Fortran:   prints  TDATE_YEAR=26
C alforce:   FAIL (prints TDATE_YEAR=** — format overflow)
      PROGRAM GAP_IDATE_YEAR_OVERFLOW
      INTEGER DATE(3), DATE1(3)
      CALL IDATE(DATE1)
      DATE(1) = DATE1(2)
      DATE(2) = DATE1(1)
      DATE(3) = DATE1(3) - 2000
      WRITE (*, 10) DATE(3)
   10 FORMAT ('TDATE_YEAR=', I2)
      END
