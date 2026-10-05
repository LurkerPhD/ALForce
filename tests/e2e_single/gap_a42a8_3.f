C gap_a42a8_3.f — Source: benchmarks/NASTRAN-95/source/mis/a42a8.f
C Production cycle: mis/a42a8   Failure: BUILD_FAIL (final bin/nastran link)
C Fortran:   passes (compiles and runs, exit 0)
C alforce:   fails (generated C++ does not LINK — relocation truncated)
C
C Root cause: cross-unit COMMON member sizing.  A unit declares
C /ZZZZZZ/ IZ(n) with a huge dimension, so the GLOBAL symbol IZ has
C dimensions [n].  Other units declare their own /ZZZZZZ/ member COREi(1)
C and EQUIVALENCE (COREi(1), IZ(1)).  common_lowering.py's EQUIVALENCE
C sizing path (src/passes/common_lowering.py) computes the alias byte
C extent from the GLOBAL IZ symbol's [n] dims instead of the local
C declaration, inflating every /BLKi/ block to n*4 bytes.  With enough
C such blocks the total COMMON data exceeds ~2GB and the linker fails
C with "relocation truncated to fit: R_X86_64_PC32".
C
C In the real NASTRAN-95 project the same pattern occurs in
C mis/extern.f + mis/eqmcks.f (EQUIVALENCE (CORE(1),IZ(1)) with the
C /ZZZZZZ/ IZ(14000000) from mds/nastran.f90) and inflates /blank/ and
C 39 other blocks to 56000000 bytes each — 2.24GB total — so bin/nastran
C fails to link.
      PROGRAM GAP_A42A8_MAIN
      COMMON /ZZZZZZ/ IZ(100000000)
      CALL SUB0
      CALL SUB1
      CALL SUB2
      CALL SUB3
      CALL SUB4
      PRINT *, 1
      END

      SUBROUTINE SUB0
      COMMON /BLK0/ CORE0(8,4)
      END

      SUBROUTINE SUB1
      COMMON /BLK1/ CORE1(8,4)
      END

      SUBROUTINE SUB2
      COMMON /BLK2/ CORE2(8,4)
      END

      SUBROUTINE SUB3
      COMMON /BLK3/ CORE3(8,4)
      END

      SUBROUTINE SUB4
      COMMON /BLK4/ CORE4(8,4)
      END

      SUBROUTINE AUX0
      INTEGER IZ(1)
      COMMON /ZZZZZZ/ CORE0(1)
      EQUIVALENCE (CORE0(1),IZ(1))
      END

      SUBROUTINE AUX1
      INTEGER IZ(1)
      COMMON /ZZZZZZ/ CORE1(1)
      EQUIVALENCE (CORE1(1),IZ(1))
      END

      SUBROUTINE AUX2
      INTEGER IZ(1)
      COMMON /ZZZZZZ/ CORE2(1)
      EQUIVALENCE (CORE2(1),IZ(1))
      END

      SUBROUTINE AUX3
      INTEGER IZ(1)
      COMMON /ZZZZZZ/ CORE3(1)
      EQUIVALENCE (CORE3(1),IZ(1))
      END

      SUBROUTINE AUX4
      INTEGER IZ(1)
      COMMON /ZZZZZZ/ CORE4(1)
      EQUIVALENCE (CORE4(1),IZ(1))
      END
