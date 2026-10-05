C     Test: ENTRY with adjustable array dimension (parameter name as dim)
C     Generator crashes when an ENTRY inherits an array parameter whose
C     dimension is another parameter (not a constant), e.g. Z(NR,1) where
C     NR is a subroutine parameter.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/sort.f
C     Original: SUBROUTINE SORT(...) with INTEGER Z(NR,1) and
C               ENTRY SORTF(...,Z,...) where Z's dim is parameter NR
C     ifort:     OK
C     alforce:   FAIL (generate: invalid literal for int() with base 10: 'NR')
      subroutine sort(nr, z)
      integer z(nr, 1)
      z(1, 1) = 10
      return

      entry sortf(nr, z)
      z(1, 1) = 99
      return
      end

      program prog
      integer z(10, 1)
      call sort(10, z)
      write(6, *) z(1, 1)
      call sortf(10, z)
      write(6, *) z(1, 1)
      end
