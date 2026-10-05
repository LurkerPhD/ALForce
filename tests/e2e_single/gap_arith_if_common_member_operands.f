C gap_arith_if_common_member_operands.f
C Prod cycle: NASTRAN curv2 (T-source mis/curv2.f:247)
C
C       IF( IDOES1 - IDSCR1 ) 670,710,680
C
C Both operands are INTEGER members of a COMMON block, so both are
C f2c::common_ref<f2c_i4> rather than plain integers.  The arithmetic IF's
C difference must therefore be taken in the REFERRED type (int), not in the
C proxy type: std::common_type of two common_ref<int> is common_ref<int>
C itself, which has no subtraction, so a helper that asks only
C std::common_type fails to compile ("no matching function for call to
C common_ref<int>::common_ref(int)").
C
C The values are chosen so the three branches are all reachable from the
C same statement shape.  RESULT=1 means the positive branch was taken,
C which is what the Fortran reference prints.
C
C Fortran: RESULT=   1
C alforce: BUILD_FAIL (curv2.o) before the common_ref unwrap was added.
      PROGRAM GAP_ARITH_IF_COMMON
      COMMON /BLK/ IA, IB
      IA = 5
      IB = 3
      IF (IA - IB) 10, 20, 30
   10 WRITE (*, 900) -1
      GOTO 99
   20 WRITE (*, 900) 0
      GOTO 99
   30 WRITE (*, 900) 1
   99 CONTINUE
  900 FORMAT ('RESULT=', I4)
      END
