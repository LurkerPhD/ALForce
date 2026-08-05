C gap_holerith_data.f -- source: benchmarks/NASTRAN-95/source/bd/itembd.f
C EDD cycle: itembd  failure: BUILD_FAIL (bisect 20260805)
C
C Block DATA with Hollerith constants (4HXXXX). deepf2c emits the
C Hollerith literal verbatim:  *(ptr) = 4HEQSS;  which C++ parses as
C numeric literal 4 + user-defined-literal suffix EQSS →
C 'unable to find numeric literal operator "operator""HEQSS"'.
C
C Expected (Fortran): the 3 Hollerith words as integers, printed.
      BLOCK DATA GAPBD
      INTEGER ITEM(3)
      COMMON /ITEMDT/ ITEM
      DATA ITEM / 4HEQSS, 4HHORG, 4HLAMS /
      END
      PROGRAM GAP_MAIN
      INTEGER ITEM(3)
      COMMON /ITEMDT/ ITEM
      PRINT *, ITEM(1), ITEM(2), ITEM(3)
      END
