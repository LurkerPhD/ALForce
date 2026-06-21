C     Test: COMMON block name case sensitivity
C     The generator must lowercase block names in F2C_COMMON() calls.
C     If it doesn't, the C++ executable will either not compile or
C     produce wrong output (COMMON mismatch).
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/a42a8.f
C     Original: COMMON /SYSTEM/ DUMMY(40), NCPW
      subroutine sub
      common /SYSTEM/ dummy(40), ncpw
      integer ncpw
      write(6, *) ncpw
      end

      program prog
      common /SYSTEM/ dummy(40), ncpw
      integer ncpw
      ncpw = 42
      call sub
      ncpw = 99
      call sub
      end
