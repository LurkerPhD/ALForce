C     gap: codegen creates duplicate declaration when a COMMON block
C     member name is promoted to a shared static because it appears
C     as an implicit variable in the subroutine body before ENTRY points.
C     With --fno-automatic (saveall=True), the codegen promotes all
C     implicit names to _f2c_shared_* statics WITHOUT checking whether
C     they are already COMMON members. This causes two declarations
C     of the same name in one scope (auto& alias + f2c::common_ref),
C     which fails to compile in C++.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/mpyq.f
C     Original: SUBROUTINE MPYQ with COMMON /MPYADX/ PREC1,
C               referenced as PREC4 = PREC1 - 1 before ENTRY points,
C               with IMPLICIT INTEGER (A-Z) and --fno-automatic
C     gfortran: OK
C     alforce:  FAIL (duplicate declaration in generated C++)
C NEEDS_FNO_AUTOMATIC
      subroutine s1(z)
      implicit integer (a-z)
      real z(1)
      common /blk/ a, b, ival, c
      ival2 = ival + b
      return

      entry s2(z)
      z(1) = ival2
      return
      end

      program prog
      implicit integer (a-z)
      real z(1)
      common /blk/ a, b, ival, c
      a = 0
      b = 20
      ival = 300
      c = 0
      z(1) = 0.0
      call s1(z)
      call s2(z)
      print *, int(z(1))
      end
