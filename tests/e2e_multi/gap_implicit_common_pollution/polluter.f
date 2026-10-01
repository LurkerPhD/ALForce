C CODEGEN_CHECK
C gap_implicit_common_pollution — implicit scalar vs cross-file COMMON member
C Source: benchmarks/NASTRAN-95/source/mis/ifp.f (COMMON /IFPDTA/ ... I(100) ...)
C         + mis/adr.f (implicit scalar I used as a DO loop index)
C Prod cycle: mis/adr  Failure: BUILD_FAIL
C
C Root cause: the scoped symbol table's lookup()/get() fall back to the
C GLOBAL scope, which holds cross-unit COMMON members.  A unit-local
C implicit scalar (adr's I loop index) that shares a name with a COMMON
C member in another file (ifp's /IFPDTA/ I(100)) is typed by the global
C COMMON member instead of getting its own unit-scope scalar symbol —
C generating arr<f2c_integer> i(100) and a g++ compile error.
C
C polluter.f declares COMMON /PCM/ I(100).  victim.f uses implicit scalar I
C as a loop index.  The generated victim.cpp must declare scalar I.
      SUBROUTINE POLLUTER
      COMMON /PCM/ I(100)
      I(1) = 0
      RETURN
      END
