C gap_a42a8_4.f — Source: benchmarks/NASTRAN-95/source/mis/a42a8.f
C Production cycle: mis/a42a8   Failure: BUILD_FAIL (final bin/nastran link)
C Fortran:   passes (compiles and runs, exit 0)
C alforce:   fails (generated C++ does not LINK — relocation truncated)
C
C Root cause: cross-unit COMMON member naming.  The main unit declares
C /ZZZZZZ/ IZ(100000000); a set of aux units each declare /ZZZZZZ/
C CORE(1) and EQUIVALENCE (CORE(1),IZ(1)); several worker units use the
C very same member name CORE inside small blocks /BLK0/../BLK5/.
C alforce's EQUIVALENCE sizing (src/passes/common_lowering.py) computes
C the alias byte extent from the GLOBAL /ZZZZZZ/ IZ symbol dims instead
C of the local declaration, so every /BLKi/ block is inflated to IZ's
C size (400MB each).  The total COMMON data then exceeds 2GB and the
C linker fails with "relocation truncated to fit: R_X86_64_PC32".
C
C This is the exact pattern seen in NASTRAN-95:
C   mds/nastran.f90   COMMON /ZZZZZZ/ IZ(14000000)
C   mis/extern.f      COMMON /ZZZZZZ/ CORE(1) ; EQUIVALENCE (CORE(1),IZ(1))
C   mis/eqmcks.f      COMMON /BLANK/ ... CORE(8,4)
C which inflates /blank/ (and 39 other blocks sharing a member name
C with /ZZZZZZ/) to 56000000 bytes each — 2.24GB total — so bin/nastran
C fails to link.
      PROGRAM GAP_A42A8_MAIN
      COMMON /ZZZZZZ/ IZ(100000000)
      CALL W0
      CALL W1
      CALL W2
      CALL W3
      CALL W4
      CALL W5
      PRINT *, 1
      END

      SUBROUTINE W0
      COMMON /BLK0/ CORE(8,4)
      END

      SUBROUTINE W1
      COMMON /BLK1/ CORE(8,4)
      END

      SUBROUTINE W2
      COMMON /BLK2/ CORE(8,4)
      END

      SUBROUTINE W3
      COMMON /BLK3/ CORE(8,4)
      END

      SUBROUTINE W4
      COMMON /BLK4/ CORE(8,4)
      END

      SUBROUTINE W5
      COMMON /BLK5/ CORE(8,4)
      END

      SUBROUTINE AUX0
      INTEGER IZ(1)
      REAL CORE
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1),IZ(1))
      END

      SUBROUTINE AUX1
      INTEGER IZ(1)
      REAL CORE
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1),IZ(1))
      END

      SUBROUTINE AUX2
      INTEGER IZ(1)
      REAL CORE
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1),IZ(1))
      END

      SUBROUTINE AUX3
      INTEGER IZ(1)
      REAL CORE
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1),IZ(1))
      END

      SUBROUTINE AUX4
      INTEGER IZ(1)
      REAL CORE
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1),IZ(1))
      END

      SUBROUTINE AUX5
      INTEGER IZ(1)
      REAL CORE
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1),IZ(1))
      END
