C gap_index_common_char.f -- source: benchmarks/NASTRAN-95/source/mis/ttlpge.f
C EDD cycle: ttlpge/conmsg/nasopn  failure: BUILD_FAIL (bisect 20260805)
C
C INDEX intrinsic on a COMMON-block CHARACTER variable:
C   COMMON /XX/ MCHNAM(2)     ! CHARACTER*8 stored via COMMON
C   NCMNAM = INDEX(MCHNAM,' ') - 1
C alforce emits  f2c::index(mchnam, " ")  where mchnam is
C common_ref<f2c::fstring<11>> → 'no matching function for call to
C index(f2c::common_ref<f2c::fstring<11> >&, const char [2])'.
C
C Expected (Fortran): prints the position of the first blank.
      PROGRAM GAP_MAIN
      CHARACTER*8 MCHNAM
      COMMON /XX/ MCHNAM
      MCHNAM = 'ABCD'
      PRINT *, INDEX(MCHNAM, ' ') - 1
      END
