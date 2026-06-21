C     Test: ENTRY with adjustable 2D array dimension (param name as dim)
C     Generator crashes when an ENTRY inherits a 2D array parameter whose
C     dimension is another parameter, e.g. L(NWDS,2) where NWDS is a param.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/sorti.f
C     Original: SUBROUTINE SORTI(...,NWDS,...) with INTEGER L(NWDS,2)
C               with ENTRY SORTI2
C     ifort:     OK
C     deepf2c:   FAIL (generate: invalid literal for int() with base 10: 'NWDS')
      subroutine sorti(nwds, l)
      integer l(nwds, 2)
      l(1, 1) = 10
      return

      entry sorti2(nwds, l)
      l(1, 2) = 99
      return
      end

      program prog
      integer l(10, 2)
      call sorti(10, l)
      write(6, *) l(1, 1)
      call sorti2(10, l)
      write(6, *) l(1, 2)
      end
